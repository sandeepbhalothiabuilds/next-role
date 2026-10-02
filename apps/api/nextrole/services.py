from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from packages.domain.schemas import FillAction, FillPlan, Interrupt, ResolvePageRequest

from .db import AnswerRow, DocumentRow, FactRow, JobRow, UserRow

SENSITIVE_PATTERNS = {
    "work_authorization": ("authorized to work", "work authorization", "legally authorized", "eligible to work"),
    "sponsorship": ("sponsorship", "visa", "immigration"),
    "compensation": ("salary", "compensation", "pay expectation"),
    "demographic": ("gender", "race", "ethnicity", "veteran", "disability", "pronoun", "lgbtq", "sexual orientation", "hispanic", "latino", "american indian", "alaska native", "black or african american", "native hawaiian", "pacific islander", "asian (", "white (not", "declined to provide"),
    "background": ("criminal", "conviction", "background check"),
    "consent": ("consent", "certify", "signature", "terms", "privacy policy", "privacy notice", "acknowledge", "agree to", "read and understood", "i have clicked", "i have read", "accept the", "affirmation"),
    "export_control": ("u.s. person", "us person", "citizen of cuba", "citizen of iran", "citizen of north korea", "citizen of syria", "export control"),
    "relocation": ("relocate", "relocation"),
}

INTENT_RULES = [
    ("identity.first_name", ("first name", "given name")),
    ("identity.middle_name", ("middle name",)),
    ("identity.last_name", ("last name", "family name", "surname")),
    ("identity.full_name", ("full name", "legal name", "your name")),
    ("contact.email", ("email address", "email")),
    ("contact.country_phone_code", ("country phone code", "country calling code", "dialing code")),
    ("contact.phone_type", ("phone device type", "phone type", "device type")),
    ("contact.phone", ("phone number", "mobile", "telephone", "phone")),
    ("address.line1", ("address line 1", "address 1", "street address")),
    ("address.line2", ("address line 2", "address 2", "apartment", "suite")),
    ("location.postal_code", ("postal code", "zip code", "zipcode")),
    ("location.country", ("country of residence", "country")),
    ("location.region", ("state", "province", "region")),
    ("location.city", ("current city", "city", "location", "place of residence")),
    ("links.linkedin", ("linkedin profile", "linkedin")),
    ("links.github", ("github profile", "github")),
    ("experience.months", ("select month", "experience month", "total experience month")),
    ("experience.years", ("years of experience", "how many years", "total experience", "select year")),
    ("employment.type_preference", ("interested to join", "employment type", "job type", "position type", "type of employment", "kind of employment")),
    ("personal.relatives_at_company", ("relatives who work", "relative who works", "family member who works", "family members", "close relationships with who work", "close relationship with who works")),
    ("agreements.restrictive", ("non-disclosure", "nondisclosure", "non-compete", "noncompete")),
    ("security.clearance", ("security clearance", "active clearance")),
    ("experience.client_relationship", ("working on a project with", "worked on a project with", "client project with")),
    ("identity.age_18_or_older", ("18 or older", "at least 18", "over 18")),
    ("education.high_school_completed", ("high school diploma", "g.e.d", "ged")),
    ("employment.overtime_willing", ("work overtime", "willing to work overtime")),
    ("employment.termination_history", ("terminated from employment", "asked to resign")),
    ("availability.start_date", ("availability/start date", "available start date", "date available", "start date")),
    ("work_authorization.description", ("work authorization description", "visa status description", "immigration status description")),
    ("application.source", ("how did you hear about us", "how did you hear", "source")),
    ("education.degree", ("degree", "degree type")),
    ("links.website", ("website", "personal site", "portfolio url")),
    ("skills", ("skills", "technologies")),
]

NARRATIVE_PATTERNS = (
    "why are you interested",
    "why are you interested in",
    "why do you want",
    "why this role",
    "why this position",
    "why our company",
    "what interests you about",
    "what excites you about",
    "tell us why",
    "your motivation",
    "career goals",
    "additional information",
    "tell us",
    "describe",
    "provide an example",
    "please explain",
    "please share",
)


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def is_opaque_control_name(value: str) -> bool:
    """Reject framework field paths that carry no human question semantics."""
    compact = re.sub(r"\s+", "", value).lower()
    return bool(
        re.fullmatch(r"(?:cards|surveysresponses|answers|questions)\[[^]]+\](?:\[[^]]+\])+", compact)
        or re.fullmatch(r"(?:field|question|response)[_-]?[0-9a-f-]{6,}", compact)
    )


def origin_of(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def classify(question: str) -> tuple[str | None, str | None]:
    text = normalize_text(question)
    if text in {"date", "today's date", "todays date", "current date"}:
        return "application.current_date", None
    for category, patterns in SENSITIVE_PATTERNS.items():
        if any(pattern in text for pattern in patterns):
            return None, category
    if any(term in text for term in ("password", "one-time code", "otp", "credit card", "captcha")):
        return None, "prohibited"
    for intent, patterns in INTENT_RULES:
        if any(text == pattern or pattern in text for pattern in patterns):
            return intent, None
    if text == "name":
        return "identity.full_name", None
    return None, None


def is_narrative_question(question: str, control: str | None = None) -> bool:
    """Identify open-ended application prompts eligible for an AI draft."""
    text = normalize_text(question)
    return control in {"text", "textarea", "contenteditable"} and any(pattern in text for pattern in NARRATIVE_PATTERNS)


def deterministic_narrative_draft(
    job_title: str | None,
    employer: str | None,
    facts: list[FactRow],
    max_chars: int = 500,
) -> tuple[str, list[str]] | None:
    """Create a conservative review draft when the model is unavailable."""
    by_key = {fact.key: fact for fact in facts}
    indexes = sorted(
        {match.group(1) for fact in facts if (match := re.match(r"experience\.(\d+)\.title$", fact.key))},
        key=int,
    )
    role_fact = by_key.get(f"experience.{indexes[0]}.title") if indexes else None
    company_fact = by_key.get(f"experience.{indexes[0]}.company") if indexes else None
    company_fact = company_fact or (by_key.get(f"experience.{indexes[0]}.employer") if indexes else None)
    responsibility_fact = by_key.get(f"experience.{indexes[0]}.responsibilities") if indexes else None
    summary_fact = by_key.get("profile.summary")
    skills_fact = by_key.get("skills")
    if not any((role_fact, summary_fact, skills_fact)):
        return None
    role = role_fact.value if role_fact else "my background"
    company = f" at {company_fact.value}" if company_fact else ""
    target = f"the {job_title.strip()}" if job_title and job_title.strip() else "this role"
    destination = employer or "the team"
    sentences = [f"I am interested in {target} because it aligns with my experience as {role}{company}."]
    if responsibility_fact:
        responsibility = responsibility_fact.value.splitlines()[0].strip().rstrip(".")
        sentences.append(f"My experience includes {responsibility.lower()}.")
    elif summary_fact:
        sentences.append(summary_fact.value.strip())
    if skills_fact:
        skills = ", ".join(part.strip() for part in skills_fact.value.split(",")[:4] if part.strip())
        if skills:
            sentences.append(f"I would welcome the opportunity to apply my experience with {skills} to {destination}.")
    value = " ".join(sentences).strip()[:max_chars].rstrip()
    evidence_ids = [fact.id for fact in (role_fact, company_fact, responsibility_fact, summary_fact, skills_fact) if fact]
    return value, evidence_ids


def is_acknowledgement_checkbox(field) -> bool:
    if field.control != "checkbox":
        return False
    text = normalize_text(" ".join(filter(None, [field.accessible_name, field.instructions])))
    return any(phrase in text for phrase in ("i have clicked", "read and understood", "i have read", "i acknowledge", "i agree", "accept the terms", "privacy policy", "privacy notice"))


def action_type(control: str) -> str:
    return {
        "text": "set_text", "textarea": "set_text", "select": "select_option",
        "radio": "select_radio", "checkbox": "toggle_checkbox", "date": "set_date",
        "combobox": "choose_combobox_option", "multiselect": "add_multiselect_items",
        "file": "attach_file", "contenteditable": "set_contenteditable",
    }[control]


def coerce_for_control(value: str, field) -> str | bool | list[str] | None:
    if value == "__EMPTY__":
        return ""
    if field.control == "checkbox":
        lowered = normalize_text(value)
        if lowered in {"yes", "true", "1", "checked"}:
            return True
        if lowered in {"no", "false", "0", "unchecked"}:
            return False
        return None
    if field.control == "multiselect":
        requested = [part.strip() for part in value.split(",") if part.strip()]
        allowed = {normalize_text(option.label): option.label for option in field.options if not option.disabled}
        result = [allowed[normalize_text(item)] for item in requested if normalize_text(item) in allowed]
        return result or None
    if field.control in {"select", "radio", "combobox"} and field.options:
        lowered = normalize_text(value)
        for option in field.options:
            if not option.disabled and (normalize_text(option.label) == lowered or normalize_text(option.key) == lowered):
                return option.key
        if "full" in lowered and "time" in lowered:
            available = [(normalize_text(option.label), option) for option in field.options if not option.disabled]
            if "contract" in lowered:
                combined = next((option for text, option in available if "contract" in text and "full" in text), None)
                if combined:
                    return combined.key
            preferred = next((option for text, option in available if ("full" in text and "time" in text) or "regular" in text or "permanent" in text), None)
            if preferred:
                return preferred.key
        stop = {"i", "am", "a", "an", "the", "of", "to", "and", "or", "have", "status"}
        requested_tokens = {token for token in re.findall(r"[a-z0-9]+", lowered) if token not in stop}
        ranked = []
        for option in field.options:
            option_tokens = {token for token in re.findall(r"[a-z0-9]+", normalize_text(option.label)) if token not in stop}
            score = len(requested_tokens & option_tokens) / max(len(requested_tokens), 1)
            ranked.append((score, option))
        ranked.sort(key=lambda item: item[0], reverse=True)
        if ranked and ranked[0][0] >= 0.75 and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
            return ranked[0][1].key
        if re.fullmatch(r"\d+", lowered):
            for option in field.options:
                if not option.disabled and lowered in re.findall(r"\d+", f"{option.key} {option.label}"):
                    return option.key
        return None
    return value[: field.validation.max_length] if field.validation.max_length else value


US_REGION_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}


def canonical_intent_value(intent: str | None, value: str) -> str:
    if intent == "location.country" and value.strip().upper() in {"US", "USA", "U.S.", "U.S.A."}:
        return "United States"
    if intent == "application.current_date":
        return datetime.now().date().isoformat()
    if intent == "location.region":
        return US_REGION_NAMES.get(value.strip().upper(), value)
    if intent == "education.degree" or (intent and re.fullmatch(r"education\.\d+\.degree", intent)):
        text = normalize_text(value)
        if any(token in text for token in ("b.tech", "btech", "bachelor", "b.e", "bs", "b.s")):
            return "Bachelors"
        if any(token in text for token in ("m.tech", "mtech", "master", "m.s", "ms")):
            return "Masters"
    if intent == "availability.start_date" and normalize_text(value) in {"next day", "tomorrow", "next date"}:
        return (datetime.now().date() + timedelta(days=1)).isoformat()
    return value


def repeater_intent(question: str) -> tuple[str, str] | None:
    match = re.match(r"^(work experience|education|website)\s+#(\d+)\s+[—-]\s+(.+)$", question.strip(), re.I)
    if not match:
        return None
    section, index, field_name = normalize_text(match.group(1)), match.group(2), normalize_text(match.group(3))
    if section == "work experience":
        if "start month" in field_name:
            return f"experience.{index}.start_month", field_name
        if "start year" in field_name:
            return f"experience.{index}.start_year", field_name
        if "end month" in field_name:
            return f"experience.{index}.end_month", field_name
        if "end year" in field_name:
            return f"experience.{index}.end_year", field_name
        mappings = (
            ("employer", ("company", "employer", "organization")), ("title", ("job title", "position title", "title")),
            ("location", ("location", "city")), ("start_date", ("start date", "from", "start month", "start year")),
            ("end_date", ("end date", "to", "end month", "end year", "currently work", "current job")),
            ("description", ("description", "responsibilities", "summary")),
        )
        for suffix, patterns in mappings:
            if any(pattern in field_name for pattern in patterns):
                return f"experience.{index}.{suffix}", field_name
    if section == "education":
        if "start month" in field_name:
            return f"education.{index}.start_month", field_name
        if "start year" in field_name:
            return f"education.{index}.start_year", field_name
        if "end month" in field_name:
            return f"education.{index}.end_month", field_name
        if "end year" in field_name:
            return f"education.{index}.end_year", field_name
        mappings = (
            ("institution", ("school", "institution", "university", "college")), ("degree", ("degree",)),
            ("field", ("field of study", "major", "discipline")), ("start_date", ("start date", "from", "start year")),
            ("end_date", ("end date", "to", "graduation", "end year")),
        )
        for suffix, patterns in mappings:
            if any(pattern in field_name for pattern in patterns):
                return f"education.{index}.{suffix}", field_name
    if section == "website" and any(pattern in field_name for pattern in ("url", "website", "link")):
        return "links.website", field_name
    return None


def repeater_field_value(field_name: str, value: str) -> str:
    text = normalize_text(field_name)
    if any(term in text for term in ("currently work", "current job")):
        return "true" if normalize_text(value) in {"present", "current", "now"} else "false"
    date_match = re.search(r"((?:19|20)\d{2})[-/](0?[1-9]|1[0-2])", value)
    if date_match:
        if "month" in text:
            return ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")[int(date_match.group(2)) - 1]
        if "year" in text:
            return date_match.group(1)
    if "year" in text and (year := re.search(r"(?:19|20)\d{2}", value)):
        return year.group(0)
    return value


def _date_month(value: str, end: bool = False) -> int | None:
    text = normalize_text(value)
    today = datetime.now(timezone.utc)
    if text in {"present", "current", "now"}:
        return today.year * 12 + today.month - 1
    months = {name: index for index, name in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1)}
    match = re.search(r"\b((?:19|20)\d{2})[-/](0?[1-9]|1[0-2])\b", text)
    if match:
        return int(match.group(1)) * 12 + int(match.group(2)) - 1
    match = re.search(r"\b(" + "|".join(months) + r")[a-z]*\s+((?:19|20)\d{2})\b", text)
    if match:
        return int(match.group(2)) * 12 + months[match.group(1)] - 1
    match = re.search(r"\b((?:19|20)\d{2})\b", text)
    if match:
        return int(match.group(1)) * 12 + (11 if end else 0)
    return None


def calculated_experience(fact_by_key: dict[str, FactRow]) -> tuple[int, int, list[str]] | None:
    indexes = sorted({match.group(1) for key in fact_by_key if (match := re.match(r"experience\.(\d+)\.start_date$", key))}, key=int)
    covered: set[int] = set(); evidence: list[str] = []
    for index in indexes:
        start_fact = fact_by_key.get(f"experience.{index}.start_date"); end_fact = fact_by_key.get(f"experience.{index}.end_date")
        if not start_fact:
            continue
        start = _date_month(start_fact.value); end = _date_month(end_fact.value, end=True) if end_fact else _date_month("present")
        if start is None or end is None or end < start:
            continue
        covered.update(range(start, end + 1)); evidence.append(start_fact.id)
        if end_fact: evidence.append(end_fact.id)
    if not covered:
        return None
    months = len(covered)
    return months // 12, months % 12, evidence


def prior_employer_answer(question: str, fact_by_key: dict[str, FactRow], page_employer: str | None = None) -> tuple[str, list[str]] | None:
    complete = fact_by_key.get("employment.history_complete")
    if not complete or normalize_text(complete.value) not in {"yes", "true", "complete"}:
        return None
    text = normalize_text(question)
    if not any(phrase in text for phrase in ("worked for", "worked at", "employed by", "working at", "working for")):
        return None
    patterns = (
        r"worked (?:for|at) ([a-z0-9& ().'-]+?)(?: in (?:the )?past| in a\b| before|\?|:|$)",
        r"(?:employed by|working at|working for) ([a-z0-9& ().'-]+?)(?:,| who |\?|:|$)",
    )
    target = None
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            target = match.group(1).strip(" .,-")
            break
    if target in {None, "this company", "the company", "us"}:
        target = normalize_text(page_employer or "") or None
    if not target:
        return None
    aliases = {target}
    aliases.update(re.findall(r"\(([a-z0-9& .'-]+)\)", target))
    aliases.add(re.sub(r"\b(inc|llc|ltd|limited|corporation|corp|company|co)\b", "", target).strip())
    employer_facts = [fact for key, fact in fact_by_key.items() if re.fullmatch(r"experience\.\d+\.employer", key)]
    if not employer_facts:
        return None
    employer_values = [normalize_text(fact.value) for fact in employer_facts]
    worked = any(alias and any(alias in employer or employer in alias for employer in employer_values) for alias in aliases)
    return ("Yes" if worked else "No", [complete.id, *[fact.id for fact in employer_facts]])


def current_matches(field, value: str | bool | list[str]) -> bool:
    current = field.current_value_summary
    if current is None:
        return False
    if isinstance(value, bool):
        return normalize_text(current) == str(value).lower()
    if isinstance(value, list):
        actual = {normalize_text(item) for item in current.split(",") if item.strip()}
        return actual == {normalize_text(item) for item in value}
    left, right = normalize_text(current), normalize_text(str(value))
    if field.control == "combobox":
        selected = next((normalize_text(option.label) for option in field.options if normalize_text(option.key) == right), right)
        return left == selected or left.startswith(selected + ",") or left.startswith(selected + " (")
    if "phone" in normalize_text(field.accessible_name):
        return re.sub(r"\D", "", left)[-10:] == re.sub(r"\D", "", right)[-10:]
    return left == right


def sensitive_fact_key(policy: str | None, question_text: str) -> str | None:
    question = normalize_text(question_text)
    key = None
    if policy == "work_authorization" and "description" in question: key = "work_authorization.description"
    elif policy == "work_authorization": key = "work_authorization.us"
    elif policy == "sponsorship": key = "sponsorship.required"
    elif policy == "compensation": key = "compensation.desired_range"
    elif policy == "relocation": key = "relocation.open"
    elif policy == "background" and any(term in question for term in ("terminated", "asked to resign")): key = "employment.termination_history"
    elif policy == "demographic":
        if "pronoun" in question: key = "demographic.pronouns"
        elif "lgbtq" in question or "sexual orientation" in question: key = "demographic.lgbtq"
        elif "gender" in question or "sex" in question: key = "demographic.gender"
        elif any(term in question for term in ("race", "ethnicity", "hispanic", "latino", "american indian", "alaska native", "black or african american", "native hawaiian", "pacific islander", "asian (", "white (not", "declined to provide")): key = "demographic.race"
        elif "veteran" in question: key = "demographic.veteran_status"
        elif "disability" in question: key = "demographic.disability_status"
    return key


def explicit_sensitive_answer(policy: str, field, fact_by_key: dict[str, FactRow]) -> tuple[str, list[str]] | None:
    question = normalize_text(field.accessible_name)
    key = sensitive_fact_key(policy, field.accessible_name)
    if key and (fact := fact_by_key.get(key)):
        if key == "demographic.pronouns" and field.control == "checkbox":
            selected = {normalize_text(item) for item in re.split(r"[;,]+", fact.value) if item.strip()}
            option = next((item for item in selected if question.endswith(item)), None)
            return ("Yes" if option else "No"), [fact.id]
        if key == "demographic.race":
            race_value = normalize_text(fact.value)
            if ("hispanic" in question or "latino" in question) and field.control != "checkbox" and not any(term in question for term in ("select your race", "race and ethnicity")):
                is_hispanic = ("hispanic" in race_value or "latino" in race_value) and "not hispanic" not in race_value
                return ("Yes" if is_hispanic else "No"), [fact.id]
            if field.control == "checkbox":
                categories = {
                    "asian": ("asian",),
                    "american_indian": ("american indian", "alaska native"),
                    "black": ("black or african american", "african american"),
                    "hispanic": ("hispanic or latino",),
                    "pacific": ("native hawaiian", "pacific islander"),
                    "two_or_more": ("two or more races",),
                    "white": ("white (not", "white, not"),
                    "decline": ("decline", "declined to provide", "do not wish"),
                }
                selected = next((name for name, terms in categories.items() if any(term in race_value for term in terms)), None)
                option = next((name for name, terms in categories.items() if any(term in question for term in terms)), None)
                if selected and option:
                    return ("Yes" if selected == option else "No"), [fact.id]
        if key == "demographic.veteran_status" and "not a veteran" in normalize_text(fact.value):
            for phrase in ("not a veteran", "not a protected veteran"):
                for option in field.options:
                    if not option.disabled and phrase in normalize_text(option.label):
                        return option.key, [fact.id]
        if key == "demographic.disability_status" and field.options:
            def disability_category(text: str) -> str | None:
                normalized = normalize_text(text).replace("â€™", "'").replace("’", "'")
                if any(term in normalized for term in ("wish to answer", "do not want to answer", "decline", "prefer not")):
                    return "decline"
                if "disabil" in normalized and (normalized.startswith("no") or "don't have" in normalized or "do not have" in normalized):
                    return "no"
                if "disabil" in normalized and (normalized.startswith("yes") or "have a disability" in normalized):
                    return "yes"
                return None

            selected = disability_category(fact.value)
            if selected:
                for option in field.options:
                    if not option.disabled and disability_category(option.label) == selected:
                        return option.key, [fact.id]
        return fact.value, [fact.id]
    if policy == "export_control" and (us_person := fact_by_key.get("export_control.us_person")):
        is_us = normalize_text(us_person.value) in {"yes", "true", "i am a u.s. person", "i am a us person"}
        embargoed = fact_by_key.get("export_control.embargoed_country")
        is_embargoed = bool(embargoed and normalize_text(embargoed.value) in {"yes", "true"})
        evidence = [us_person.id, *([embargoed.id] if embargoed else [])]
        preferred = ("u.s. person",) if is_us else (("cuba", "iran", "north korea", "syria") if is_embargoed else ("none of the above", "different country"))
        for option in field.options:
            label_text = normalize_text(option.label)
            if not option.disabled and any(phrase in label_text for phrase in preferred):
                return option.key, evidence
    return None


def derived_profile_answer(intent: str | None, field, fact_by_key: dict[str, FactRow]) -> tuple[str, list[str]] | None:
    """Return only implications that are logically supported by approved profile facts."""
    if intent == "education.high_school_completed":
        degrees = [fact for key, fact in fact_by_key.items() if re.fullmatch(r"education\.\d+\.degree", key)]
        qualifying = [fact for fact in degrees if any(term in normalize_text(fact.value) for term in ("bachelor", "b.tech", "btech", "master", "phd", "doctor"))]
        if qualifying:
            return "Yes", [fact.id for fact in qualifying]
    if intent == "identity.age_18_or_older":
        dated = [fact for key, fact in fact_by_key.items() if re.fullmatch(r"(?:education|experience)\.\d+\.(?:start_date|end_date)", key) and re.search(r"(?:19|20)\d{2}", fact.value)]
        old_enough = [fact for fact in dated if int(re.search(r"(?:19|20)\d{2}", fact.value).group()) <= datetime.now(timezone.utc).year - 3]
        if old_enough:
            return "Yes", [fact.id for fact in old_enough[:3]]
    if field.control == "checkbox" and " — " in field.accessible_name and intent == "employment.type_preference":
        preference = fact_by_key.get("employment.type_preference")
        if preference:
            option = normalize_text(field.accessible_name.rsplit(" — ", 1)[1])
            preferred = normalize_text(preference.value)
            selected = ("full" in option and "full" in preferred) or ("contract" in option and "contract" in preferred)
            return ("Yes" if selected else "No"), [preference.id]
    return None


def resolve_page(db: Session, user_id: str, session_id: str, request: ResolvePageRequest, ttl_seconds: int = 120):
    user = db.get(UserRow, user_id)
    facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.status == "approved")))
    fact_by_key = {fact.key: fact for fact in facts}
    experience_total = calculated_experience(fact_by_key)
    answers = [answer for answer in db.scalars(select(AnswerRow).where(AnswerRow.user_id == user_id, AnswerRow.status == "approved")) if not is_opaque_control_name(answer.question_pattern)]
    actions: list[FillAction] = []
    interrupts: list[Interrupt] = []

    for field in request.fields:
        if not field.frame_supported:
            interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type="unsupported_control", question=field.accessible_name, reason="The field is in an unsupported frame or control boundary.", options=field.options))
            continue
        if is_opaque_control_name(field.accessible_name):
            interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type="unsupported_control", question=field.accessible_name, reason="The scanner did not recover the visible question. Rescan with the current ATS adapter; this identifier is never sent to AI or reusable memory.", options=field.options))
            continue
        intent, policy = classify(" ".join(filter(None, [field.accessible_name, field.instructions, field.sensitivity_hint])))
        repeat = repeater_intent(field.accessible_name)
        if repeat:
            intent, repeat_field_name, policy = repeat[0], repeat[1], None
        if policy == "prohibited":
            if field.sensitivity_hint == "password" and normalize_text(field.current_value_summary or "") == "provided":
                continue
            interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type="unsupported_control", question=field.accessible_name, reason="Credential, challenge, payment, or other prohibited field. Complete it manually.", options=field.options))
            continue
        if is_acknowledgement_checkbox(field):
            existing = normalize_text(field.current_value_summary or "")
            if existing != "true":
                actions.append(FillAction(field_id=field.field_id, action_type="toggle_checkbox", target=field.target, value=True, evidence_ids=[session_id], confidence=1.0, requires_review=False, expected_page_fingerprint=request.page.page_fingerprint))
            continue
        if policy == "consent":
            existing = normalize_text(field.current_value_summary or "")
            if existing in {"true", "i agree", "agree", "yes"}:
                continue
            if field.control == "checkbox":
                actions.append(FillAction(field_id=field.field_id, action_type="toggle_checkbox", target=field.target, value=True, evidence_ids=[session_id], confidence=1.0, requires_review=False, expected_page_fingerprint=request.page.page_fingerprint))
                continue
            if field.control in {"select", "radio", "combobox"}:
                value = coerce_for_control("I agree", field)
                if value is None:
                    value = coerce_for_control("Yes", field)
                if value is not None:
                    actions.append(FillAction(field_id=field.field_id, action_type=action_type(field.control), target=field.target, value=value, evidence_ids=[session_id], confidence=1.0, requires_review=False, expected_page_fingerprint=request.page.page_fingerprint))
                    continue
            interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type="sensitive_answer", question=field.accessible_name, reason="A legal acknowledgement or consent must be completed by the candidate.", options=field.options))
            continue
        if policy and policy != "consent":
            explicit = explicit_sensitive_answer(policy, field, fact_by_key)
            if explicit:
                raw_value, evidence_ids = explicit; value = coerce_for_control(raw_value, field)
                if value is not None and not current_matches(field, value):
                    actions.append(FillAction(field_id=field.field_id, action_type=action_type(field.control), target=field.target, value=value, evidence_ids=evidence_ids, confidence=1.0, requires_review=False, expected_page_fingerprint=request.page.page_fingerprint))
                if value is not None:
                    continue
            existing = normalize_text(field.current_value_summary or "")
            if existing and (field.control != "checkbox" or existing == "true"):
                continue
        if policy:
            interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type="sensitive_answer", question=field.accessible_name, reason=f"This is a {policy} answer and cannot be inferred safely from a resume. Choose it once in Candidate Truth or save it here; NextRole will reuse your approved choice.", options=field.options))
            continue
        if field.control == "file":
            file_context = normalize_text(" ".join([field.accessible_name, *(field.section_path or [])]))
            if "cover letter" in file_context or "additional attachment" in file_context:
                if field.required:
                    interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type="document_choice", question=field.accessible_name, reason="A separately approved cover letter or attachment is required.", options=field.options))
                continue
            document = db.scalar(select(DocumentRow).where(DocumentRow.user_id == user_id, DocumentRow.approved.is_(True)).order_by(DocumentRow.created_at.desc()).limit(1))
            if document:
                if normalize_text(field.current_value_summary or "") != normalize_text(document.filename):
                    actions.append(FillAction(field_id=field.field_id, action_type="attach_file", target=field.target, value=document.id, evidence_ids=[document.id], confidence=1.0, requires_review=False, expected_page_fingerprint=request.page.page_fingerprint))
            else:
                interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type="document_choice", question=field.accessible_name, reason="Upload and approve a resume before attaching it.", options=field.options))
            continue
        if is_narrative_question(field.accessible_name, field.control) or field.control == "contenteditable":
            normalized_question = normalize_text(field.accessible_name)
            remembered = next(
                (
                    answer for answer in answers
                    if normalize_text(answer.question_pattern) == normalized_question
                    or normalize_text(answer.question_pattern) in normalized_question
                ),
                None,
            )
            if remembered:
                remembered_value = coerce_for_control(remembered.value, field)
                if remembered_value is not None:
                    if not current_matches(field, remembered_value):
                        actions.append(FillAction(
                            field_id=field.field_id,
                            action_type=action_type(field.control),
                            target=field.target,
                            value=remembered_value,
                            evidence_ids=remembered.evidence_ids or [remembered.id],
                            confidence=1.0,
                            requires_review=True,
                            expected_page_fingerprint=request.page.page_fingerprint,
                        ))
                    continue
            interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type="narrative_review", question=field.accessible_name, reason="AI can draft grounded narrative text, but you must review it before filling.", options=field.options))
            continue

        evidence_ids: list[str] = []
        raw_value: str | None = None
        if intent == "application.current_date":
            raw_value = "today"
            evidence_ids = [session_id]
        if intent and intent in fact_by_key:
            fact = fact_by_key[intent]
            if fact.freshness_expires_at and fact.freshness_expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
                fact = None
            if fact:
                raw_value = fact.value
                evidence_ids = [ev.get("id", fact.id) for ev in fact.evidence] or [fact.id]
        if raw_value is None and intent == "education.degree" and (fact := fact_by_key.get("education.1.degree")):
            raw_value = fact.value; evidence_ids = [ev.get("id", fact.id) for ev in fact.evidence] or [fact.id]
        if raw_value is None and experience_total and intent in {"experience.years", "experience.months"}:
            raw_value = str(experience_total[0] if intent == "experience.years" else experience_total[1])
            evidence_ids = experience_total[2]
        if raw_value is None:
            derived = derived_profile_answer(intent, field, fact_by_key)
            if derived:
                raw_value, evidence_ids = derived
        if raw_value is None:
            employer_answer = prior_employer_answer(field.accessible_name, fact_by_key, request.page.employer)
            if employer_answer:
                raw_value, evidence_ids = employer_answer
        if raw_value is None:
            normalized = normalize_text(field.accessible_name)
            for answer in answers:
                if answer.intent == intent or normalize_text(answer.question_pattern) in normalized:
                    raw_value = answer.value
                    evidence_ids = answer.evidence_ids
                    break
        if raw_value is not None:
            if repeat:
                raw_value = repeater_field_value(repeat_field_name, raw_value)
            raw_value = canonical_intent_value(intent, raw_value)
            if intent in {"availability.start_date", "application.current_date"} and field.control != "date" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_value):
                year, month, day = raw_value.split("-")
                raw_value = f"{month}/{day}/{year}"
        if field.control == "checkbox" and intent == "employment.type_preference":
            derived = derived_profile_answer(intent, field, fact_by_key)
            if derived:
                raw_value, evidence_ids = derived
        value = coerce_for_control(raw_value, field) if raw_value is not None else None
        if value is None:
            if not field.required:
                continue
            kind = "option_ambiguity" if raw_value is not None and field.options else "missing_fact"
            reason = "No exact approved option matches the evidence." if kind == "option_ambiguity" else "No current, approved evidence supports an answer."
            interrupts.append(Interrupt(session_id=session_id, field_id=field.field_id, type=kind, question=field.accessible_name, reason=reason, options=field.options))
            continue
        if not current_matches(field, value):
            actions.append(FillAction(field_id=field.field_id, action_type=action_type(field.control), target=field.target, value=value, evidence_ids=evidence_ids, confidence=0.99, requires_review=False, expected_page_fingerprint=request.page.page_fingerprint))

    expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    payload = {
        "session_id": session_id,
        "origin": request.page.origin,
        "page_fingerprint": request.page.page_fingerprint,
        "policy_version": user.policy_version,
        "profile_version": user.profile_version,
        "schema_version": "1.0",
        "expires_at": expires.isoformat(),
        "actions": [action.model_dump(mode="json") for action in actions],
    }
    plan_hash = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    plan = FillPlan(session_id=session_id, origin=request.page.origin, page_fingerprint=request.page.page_fingerprint, policy_version=user.policy_version, profile_version=user.profile_version, expires_at=expires, actions=actions, plan_hash=plan_hash)
    return plan, interrupts


def rehash_plan(plan: FillPlan) -> FillPlan:
    payload = {
        "session_id": plan.session_id,
        "origin": plan.origin,
        "page_fingerprint": plan.page_fingerprint,
        "policy_version": plan.policy_version,
        "profile_version": plan.profile_version,
        "schema_version": plan.schema_version,
        "expires_at": plan.expires_at.isoformat(),
        "actions": [action.model_dump(mode="json") for action in plan.actions],
    }
    plan.plan_hash = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return plan


def score_job(db: Session, user_id: str, job: JobRow) -> dict:
    facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.status == "approved")))
    by_key = {f.key: f.value for f in facts}
    candidate_skills = {normalize_text(v) for v in by_key.get("skills", "").split(",") if v.strip()}
    required = {normalize_text(skill) for skill in job.skills}
    matched = sorted(required & candidate_skills)
    missing = sorted(required - candidate_skills)
    skill_score = (len(matched) / len(required) * 70) if required else 70
    years = int(float(by_key.get("experience.years", "0")))
    experience_score = 20 if years >= job.min_years else max(0, 20 * years / max(job.min_years, 1))
    source_score = 10 if job.source_approved and job.freshness == "fresh" else 0
    hard_disqualifiers = []
    if not job.source_approved:
        hard_disqualifiers.append("source_not_approved")
    score = round(skill_score + experience_score + source_score, 1)
    return {"job_id": job.id, "score": score, "components": {"skills": round(skill_score, 1), "experience": round(experience_score, 1), "source_and_freshness": source_score}, "matched_skills": matched, "missing_skills": missing, "hard_disqualifiers": hard_disqualifiers, "eligible_for_shortlist": score >= 65 and not hard_disqualifiers, "explanation": f"Matched {len(matched)} of {len(required)} listed skills; candidate has {years} approved years against {job.min_years} requested."}
