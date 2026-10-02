from __future__ import annotations

"""Field-level resume validation and bounded repair.

The model is useful for semantic extraction, but it is not trusted to decide
whether a value belongs in ``employer`` or ``responsibilities``.  This agent
keeps that decision explicit and evidence-grounded:

* deterministic boundaries are authoritative for role, employer, client and
  date fields;
* narrative-looking company values are rejected;
* repeated responsibility claims are collapsed without dropping distinct
  claims; and
* an optional model repair is run only when the critic finds a problem, then
  the repaired result is checked again.
"""

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from apps.api.nextrole.model_gateway import ResumeProfile
from apps.api.nextrole.resume_parser import _coalesce_certification_lines, merge_resume_profiles


@dataclass(frozen=True)
class ResumeValidationIssue:
    code: str
    path: str
    severity: str
    message: str
    source: str = "resume"


@dataclass
class ResumeValidationReport:
    status: str = "passed"
    issues: list[ResumeValidationIssue] = field(default_factory=list)
    repairs: list[str] = field(default_factory=list)
    model_repair_used: bool = False
    iterations: int = 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "issues": [asdict(item) for item in self.issues],
            "repairs": list(self.repairs),
            "model_repair_used": self.model_repair_used,
            "iterations": self.iterations,
        }


_NARRATIVE_START = re.compile(
    r"^(?:project\s*[:\-]|responsibilit(?:y|ies)\s*[:\-]|role\s*[:\-]|"
    r"built\b|led\b|developed\b|designed\b|managed\b|served\b|"
    r"architect(?:ed|ure)?\b|worked\b|created\b|implemented\b)",
    re.I,
)
_NARRATIVE_WORDS = re.compile(
    r"\b(?:delivered|responsible|responsibilities|platform|service|solution|"
    r"modernization|migration|improved|reduced|developing|engineering)\b",
    re.I,
)
_DATE_YEAR = re.compile(
    r"(?:\b(?:19|20)\d{2}\b|\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s*[’']?\s*\d{2}\b)",
    re.I,
)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _key(value: Any) -> str:
    return _text(value).casefold()


def _dedupe(values: list[Any]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        item = _text(value)
        marker = item.casefold()
        if item and marker not in seen:
            seen.add(marker)
            result.append(item)
    return result


def _clean_responsibilities(values: list[Any], experience: dict[str, Any]) -> list[str]:
    """Remove layout rows that are not candidate responsibilities.

    PDF extraction frequently places the employer/client/location row at the
    beginning of a model-emitted bullet list. A pipe-delimited row containing
    a recognizable location is a header, not narrative work history.
    """
    header_values = {
        _key(experience.get("employer")),
        _key(experience.get("company")),
        _key(experience.get("client")),
        _key(experience.get("location")),
    }
    result: list[str] = []
    for item in _dedupe(values):
        marker = _key(item)
        if re.fullmatch(r"(?:page\s*)?\d+", marker) or re.fullmatch(r"page\s+\d+", marker):
            continue
        if marker in header_values and marker:
            continue
        if "|" in item and re.search(r"\|\s*[^|,]+,\s*(?:[A-Z]{2}|India|Canada|United States|USA)\b", item, re.I):
            continue
        result.append(item)
    return result


def _has_duplicates(values: list[Any]) -> bool:
    return len(_dedupe(values)) < len([item for item in values if _text(item)])


def looks_like_narrative(value: Any) -> bool:
    text = _text(value)
    if not text:
        return False
    return bool(
        _NARRATIVE_START.search(text)
        or len(text) > 140
        or (len(text.split()) >= 10 and _NARRATIVE_WORDS.search(text))
    )


def _has_valid_company(value: Any) -> bool:
    text = _text(value)
    return bool(text) and not looks_like_narrative(text)


def _same_or_empty(left: Any, right: Any) -> bool:
    return not _text(left) or not _text(right) or _key(left) == _key(right)


class ResumeProfileCriticAgent:
    name = "resume_profile_critic"
    version = "1.0.0"

    @classmethod
    def inspect(cls, profile: ResumeProfile, structural: ResumeProfile) -> ResumeValidationReport:
        report = ResumeValidationReport()
        experiences = profile.experiences
        structural_experiences = structural.experiences

        if structural_experiences and len(experiences) != len(structural_experiences):
            report.issues.append(
                ResumeValidationIssue(
                    "experience_count_mismatch",
                    "experiences",
                    "error",
                    f"Model returned {len(experiences)} experience records; resume boundaries identify {len(structural_experiences)}.",
                )
            )

        for index, experience in enumerate(experiences, 1):
            path = f"experience.{index}"
            if not _has_valid_company(experience.employer):
                report.issues.append(
                    ResumeValidationIssue(
                        "company_contains_narrative",
                        f"{path}.employer",
                        "error",
                        "Employer is a project, responsibility, or narrative sentence rather than an organization name.",
                    )
                )
            if not _text(experience.title) or looks_like_narrative(experience.title):
                report.issues.append(
                    ResumeValidationIssue(
                        "role_invalid",
                        f"{path}.title",
                        "error",
                        "Role is missing or contains narrative content.",
                    )
                )
            if experience.client and looks_like_narrative(experience.client):
                report.issues.append(
                    ResumeValidationIssue(
                        "client_contains_narrative",
                        f"{path}.client",
                        "error",
                        "Client value contains narrative content rather than a client or account name.",
                    )
                )
            if experience.start_date and not _DATE_YEAR.search(experience.start_date):
                report.issues.append(
                    ResumeValidationIssue(
                        "start_date_invalid",
                        f"{path}.start_date",
                        "error",
                        "Start date has no recognizable year.",
                    )
                )
            if experience.end_date and experience.end_date.casefold() not in {"present", "current"} and not _DATE_YEAR.search(experience.end_date):
                report.issues.append(
                    ResumeValidationIssue(
                        "end_date_invalid",
                        f"{path}.end_date",
                        "error",
                        "End date has no recognizable year.",
                    )
                )
            bullets = _dedupe([*experience.bullets, *experience.responsibilities])
            if _has_duplicates(experience.bullets) or _has_duplicates(experience.responsibilities):
                report.issues.append(
                    ResumeValidationIssue(
                        "duplicate_responsibility",
                        f"{path}.responsibilities",
                        "warning",
                        "The same responsibility appears more than once across responsibility fields.",
                    )
                )
            if experience.employer and any(_key(experience.employer) == _key(item) for item in bullets):
                report.issues.append(
                    ResumeValidationIssue(
                        "company_repeated_as_responsibility",
                        f"{path}.employer",
                        "error",
                        "Employer was also emitted as a responsibility, indicating a boundary mapping error.",
                    )
                )

            if index <= len(structural_experiences):
                source = structural_experiences[index - 1]
                for field_name in ("employer", "title", "start_date", "end_date"):
                    if not _same_or_empty(getattr(experience, field_name), getattr(source, field_name)):
                        report.issues.append(
                            ResumeValidationIssue(
                                "boundary_mismatch",
                                f"{path}.{field_name}",
                                "error",
                                f"Model value does not match the resume boundary for {field_name}.",
                            )
                        )

        for index, education in enumerate(profile.education, 1):
            if not _text(education.institution) or looks_like_narrative(education.institution):
                report.issues.append(
                    ResumeValidationIssue(
                        "education_institution_invalid",
                        f"education.{index}.institution",
                        "error",
                        "Education institution is missing or contains narrative content.",
                    )
                )

        report.status = "needs_repair" if any(item.severity == "error" for item in report.issues) else "passed"
        return report


class ResumeProfileRepairAgent:
    name = "resume_profile_repair"
    version = "1.0.0"

    @classmethod
    def deterministic_repair(cls, profile: ResumeProfile, structural: ResumeProfile) -> tuple[ResumeProfile, list[str]]:
        """Repair fields whose source boundaries are deterministic.

        The structural parser is intentionally conservative. It is allowed to
        overwrite employer/client/title/date fields because those fields come
        from the role header and date range, not from semantic interpretation.
        It is not allowed to erase model-only project, accomplishment, or
        technology details.
        """
        data = profile.model_dump(mode="python")
        model_experiences = data.get("experiences") or []
        source_experiences = structural.model_dump(mode="python").get("experiences") or []
        repaired_experiences: list[dict[str, Any]] = []
        repairs: list[str] = []

        for index, source in enumerate(source_experiences):
            model = dict(model_experiences[index]) if index < len(model_experiences) else {}
            merged = dict(model)
            for field_name in (
                "employer", "company", "client", "organization", "title", "location",
                "start_date", "end_date", "start_month", "start_year", "end_month",
                "end_year", "start_date_normalized", "end_date_normalized", "current",
                "raw_date_range", "project_name",
            ):
                if source.get(field_name) not in (None, ""):
                    if merged.get(field_name) != source[field_name]:
                        repairs.append(f"experience.{index + 1}.{field_name}")
                    merged[field_name] = source[field_name]

            source_bullets = _clean_responsibilities(
                [*(source.get("bullets") or []), *(source.get("responsibilities") or [])],
                source,
            )
            model_bullets = _clean_responsibilities(
                [*(model.get("bullets") or []), *(model.get("responsibilities") or [])],
                merged,
            )
            # The source-bounded list is the canonical responsibility list.
            # Merging model bullets back in can reintroduce column text,
            # duplicate claims, and project descriptions as responsibilities.
            bullets = source_bullets or model_bullets
            if bullets:
                merged["bullets"] = bullets
                merged["responsibilities"] = bullets
            if source.get("description"):
                merged["description"] = source["description"]
            elif bullets:
                merged["description"] = "\n".join(bullets)
            repaired_experiences.append(merged)

        if repaired_experiences:
            if len(model_experiences) != len(repaired_experiences):
                repairs.append("experiences.boundaries")
            data["experiences"] = repaired_experiences

        source_education = structural.model_dump(mode="python").get("education") or []
        model_education = data.get("education") or []
        education: list[dict[str, Any]] = []
        for index, source in enumerate(source_education):
            merged = dict(model_education[index]) if index < len(model_education) else {}
            for field_name in (
                "institution", "degree", "field_of_study", "start_date", "end_date",
                "start_month", "start_year", "end_month", "end_year", "current", "location",
            ):
                if source.get(field_name) not in (None, ""):
                    if merged.get(field_name) != source[field_name]:
                        repairs.append(f"education.{index + 1}.{field_name}")
                    merged[field_name] = source[field_name]
            education.append(merged)
        if education:
            data["education"] = education

        certifications: list[str] = []
        records: dict[str, dict[str, Any]] = {}
        for record in [*(structural.model_dump(mode="python").get("certification_records") or []), *(data.get("certification_records") or [])]:
            for name in _coalesce_certification_lines([record.get("name")]):
                if name:
                    records.setdefault(name.casefold(), {**record, "name": name})
                    if name.casefold() not in {_key(item) for item in certifications}:
                        certifications.append(name)
        data["certifications"] = certifications
        data["certification_records"] = [records[item.casefold()] for item in certifications]
        return ResumeProfile.model_validate(data), list(dict.fromkeys(repairs))


async def validate_and_repair_resume(profile: ResumeProfile, resume_text: str, model_gateway: Any | None = None) -> tuple[ResumeProfile, ResumeValidationReport, list[str]]:
    """Run bounded deterministic + model-assisted validation.

    A provider may repair only after the critic reports an error. The final
    deterministic repair is always applied and the final report is returned to
    the caller for the candidate review UI and trace metadata.
    """
    from apps.api.nextrole.resume_parser import structured_resume_profile

    structural = structured_resume_profile(resume_text)
    original = profile.model_dump(mode="python")
    current = merge_resume_profiles(profile, structural)
    merged_data = current.model_dump(mode="python")
    merge_repairs: list[str] = []
    for index, experience in enumerate(merged_data.get("experiences") or []):
        before = (original.get("experiences") or [])[index] if index < len(original.get("experiences") or []) else {}
        for field_name in (
            "employer", "company", "client", "organization", "title", "location",
            "start_date", "end_date", "start_month", "start_year", "end_month", "end_year",
            "bullets", "responsibilities", "description",
        ):
            if before.get(field_name) != experience.get(field_name):
                merge_repairs.append(f"experience.{index + 1}.{field_name}")
    current, deterministic_repairs = ResumeProfileRepairAgent.deterministic_repair(current, structural)
    report = ResumeProfileCriticAgent.inspect(current, structural)
    report.repairs.extend([*merge_repairs, *deterministic_repairs])
    report.iterations = 1
    agent_steps = [ResumeProfileCriticAgent.name]

    repair_method = getattr(model_gateway, "repair_resume_profile", None) if model_gateway and model_gateway.enabled else None
    if report.status == "needs_repair" and repair_method:
        try:
            model_repaired = await repair_method(
                resume_text,
                current,
                [asdict(item) for item in report.issues],
            )
            current = merge_resume_profiles(model_repaired, structural)
            current, model_repairs = ResumeProfileRepairAgent.deterministic_repair(current, structural)
            report.repairs.extend(model_repairs)
            report.model_repair_used = True
            report.iterations = 2
            agent_steps.append(ResumeProfileRepairAgent.name)
        except Exception:
            # A model repair is an optimization, never a reason to discard a
            # deterministic profile. The original issue report remains visible
            # to the reviewer and the final gate still runs below.
            report.repairs.append("model_repair_failed_closed_safe")

    final_report = ResumeProfileCriticAgent.inspect(current, structural)
    final_report.repairs = list(dict.fromkeys(report.repairs))
    final_report.model_repair_used = report.model_repair_used
    final_report.iterations = report.iterations
    if final_report.status == "passed" and final_report.repairs:
        final_report.status = "repaired"
    return current, final_report, agent_steps
