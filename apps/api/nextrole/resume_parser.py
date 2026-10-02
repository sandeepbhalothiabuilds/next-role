from __future__ import annotations

import ast
import io
import json
import os
import re
import tempfile
from html import unescape
from pathlib import Path
from typing import TYPE_CHECKING, Any

from docx import Document
from pypdf import PdfReader

if TYPE_CHECKING:
    from .model_gateway import ResumeProfile


MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 500_000
# Increment when extraction/validation semantics change. Existing uploads with
# an older snapshot are parsed again instead of being incorrectly treated as
# an unchanged duplicate.
RESUME_PIPELINE_VERSION = "2026-10-02.1"

SKILL_CATALOG = (
    "Python", "Java", "C#", "C++", "Go", "Rust", "JavaScript", "TypeScript", "React",
    "Angular", "Vue", "Node.js", "FastAPI", "Django", "Flask", "Spring", ".NET", "AWS",
    "Azure", "GCP", "Docker", "Kubernetes", "Terraform", "PostgreSQL", "MySQL", "MongoDB",
    "Redis", "Kafka", "Spark", "Databricks", "Snowflake", "SQL", "Machine Learning",
    "Artificial Intelligence", "LLM", "LangChain", "Git", "Jenkins", "GitHub Actions",
    "REST", "GraphQL", "Microservices", "Linux", "Agile", "Scrum", "Product Management",
    "Project Management", "Data Analysis", "Tableau", "Power BI", "Excel", "Salesforce",
)

SECTION_HEADINGS = {
    "summary": {"summary", "career summary", "professional summary", "professional profile", "profile", "objective"},
    "experience": {"experience", "professional experience", "work experience", "work history", "employment", "career history", "previous work experiences", "previous experience"},
    "education": {"education", "academic background", "certifications education", "certifications and education", "certifications & education"},
    "skills": {"skills", "technical skills", "core competencies", "technologies", "core technologies", "technical expertise"},
}

_ALL_SECTION_HEADINGS = {
    "summary", "career summary", "professional summary", "professional profile", "profile", "objective",
    "experience", "professional experience", "work experience", "work history", "employment", "career history", "previous work experiences", "previous experience",
    "education", "academic background", "certifications", "certifications education", "training & certifications", "training and certifications",
    "certifications and education", "certifications & education", "skills", "technical skills", "core competencies",
    "technologies", "core technologies", "core ai architecture skills", "technical expertise", "career impact", "awards", "awards and recognition",
    "selected genai architecture outcomes", "key expertise", "project management & collaboration", "other",
    "core technology & architecture expertise", "aws certifications", "awards & recognition",
    "additional information", "volunteering", "languages", "projects", "academic", "honors & awards", "hobbies & interests",
}

_EXPERIENCE_NOISE_HEADINGS = {
    "cloud & aws services",
    "vector databases & search",
    "architecture & engineering practices",
    "ci/cd & devops",
    "application monitoring & observability",
    "project management & collaboration",
    "accomplishments",
    "responsibilities",
    "duties",
    "key responsibilities",
}

# Keep the candidate-facing profile useful. A skills column can contain
# hundreds of tokens; matching and autofill need the strongest canonical skills.
CORE_SKILL_CATALOG = (
    "Generative AI", "Agentic AI", "Amazon Bedrock", "Bedrock Agents", "Bedrock Knowledge Bases",
    "Prompt Engineering", "Retrieval-Augmented Generation (RAG)", "AI Agents", "LLM Evaluation",
    "AI Guardrails", "AI Governance", "AI Cost Optimization", "AI Workflow Orchestration",
    "LangChain", "LangGraph", "Model Context Protocol (MCP)", "Boto3", "Pydantic", "FastAPI",
    "Python", "Java", "Spring Boot", "JPA", "JavaScript", "Angular", "REST APIs", "SQL",
    "PostgreSQL", "JUnit", "Mockito", "Maven", "Gradle", "Selenium", "AWS Serverless",
    "Amazon Textract", "Terraform", "Microservices Architecture", "Serverless Architecture",
    "Event-Driven Architecture", "Distributed Systems", "Git", "Jenkins", "GitLab CI/CD",
    "Infrastructure as Code (IaC)", "OpenSearch", "Pinecone", "ChromaDB", "Agile", "Scrum",
)

_MONTHS = {
    "jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05", "jun": "06",
    "jul": "07", "aug": "08", "sep": "09", "sept": "09", "oct": "10", "nov": "11", "dec": "12",
}
_DATE_TOKEN = r"(?:(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)[.]?\s*[’']?\s*\d{2,4}|(?:19|20)\d{2}|\d{1,2}[/-]\d{4})"
_DATE_RANGE_RE = re.compile(
    rf"(?P<start>{_DATE_TOKEN})\s*(?:-|–|—|â€“|â€”|to|through)\s*(?P<end>present|current|{_DATE_TOKEN})",
    re.I,
)


_DATE_WORD_ALT = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)[.]?\s*[-/]?\s*\d{2,4}"
_DATE_ATOM_ALT = rf"(?:{_DATE_WORD_ALT}|(?:19|20)\d{{2}}|\d{{1,2}}[/-]\d{{4}})"
_DATE_RANGE_ALT_RE = re.compile(
    rf"(?P<start>{_DATE_ATOM_ALT})\s*(?:-|[\u2013\u2014\ufffd]|to|through)\s*(?P<end>present|current|{_DATE_ATOM_ALT})",
    re.I,
)


def _heading(line: str) -> str:
    """Normalize common PDF extraction noise before comparing section headings."""
    value = line.replace("�", " ").replace("•", " ").replace("|", " ")
    value = re.sub(r"[^a-z0-9& ]", "", value.lower())
    return re.sub(r"\s+", " ", value).strip()


def _resume_lines(text: str, *, preserve_blank: bool = False) -> list[str]:
    lines: list[str] = []
    inline_heading = re.compile(
        r"^(?P<head>summary|professional\s+summary|professional\s+profile|profile|objective|"
        r"experience|professional\s+experience|work\s+experience|work\s+history|employment|career\s+history|"
        r"education|academic\s+background|certifications?(?:\s+(?:and|&)\s+education)?|"
        r"training\s*(?:and|&)\s*certifications?|skills|technical\s+skills|core\s+competencies|"
        r"technologies|core\s+technologies|technical\s+expertise)\s*[:\-]\s+(?P<body>.+)$",
        re.I,
    )
    for raw_line in text.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line:
            if preserve_blank and lines and lines[-1] != "":
                lines.append("")
            continue
        match = inline_heading.match(line)
        if match and _heading(match.group("head")) in _ALL_SECTION_HEADINGS:
            lines.extend([match.group("head").strip(), match.group("body").strip()])
        else:
            lines.append(line)
    return lines


def _clean_bullet(line: str) -> str:
    return re.sub(r"^[\s\u2022\u25aa\u25cf\u25e6\u2043\-\u2013\u2014\ufeff\ufffd]+", "", line).strip()


def _is_bullet(line: str) -> bool:
    return bool(re.match(r"^\s*(?:[\u2022\u25aa\u25cf\u25e6\u2043\-\u2013\u2014\uFFFD]|â€¢|â—|â—¦)", line))


def _looks_like_responsibility_start(line: str) -> bool:
    """Recognize paragraph-style responsibility bullets from DOC/DOCX exports."""
    return bool(re.match(
        r"^(?:worked|developed|implemented|designed|created|built|led|managed|configured|integrated|used|utilized|performed|responsible|collaborated|gained|participated|involved|experienced|extensively|successfully|actively|maintained|provided|contributed|architected|owned|drove|driving|served|serve|analyzed|optimized|spearheaded|proposed|established|delivered|deployed|set up|leveraged|supported|planned|initiated|handled|ensured)\b",
        line.strip(),
        re.I,
    ))


def _is_page_header(line: str) -> bool:
    return bool(re.search(r"\bpage\s+\d+\b", line, re.I))


def _date_parts(value: str | None) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    normalized = value.strip().lower().replace(".", "")
    normalized = re.sub(r"\s*[’']\s*", " ", normalized)
    month_match = re.match(r"([a-z]+)[\s/-]+(\d{2,4})$", normalized)
    if month_match:
        month = _MONTHS.get(month_match.group(1)[:4], _MONTHS.get(month_match.group(1)[:3]))
        if month:
            year = month_match.group(2)
            year = f"20{year}" if len(year) == 2 and int(year) < 70 else f"19{year}" if len(year) == 2 else year
            return f"{year}-{month}", f"{year}-{month}"
    year_month = re.match(r"(\d{1,2})[/-](\d{4})$", normalized)
    if year_month:
        return f"{year_month.group(2)}-{int(year_month.group(1)):02d}", f"{year_month.group(2)}-{int(year_month.group(1)):02d}"
    if re.fullmatch(r"(?:19|20)\d{2}", normalized):
        return normalized, normalized
    if normalized in {"present", "current"}:
        return "Present", "Present"
    return value.strip(), value.strip()


def _date_components(value: str | None) -> tuple[str | None, str | None]:
    """Return human-friendly month and year values for ATS month/year fields."""
    if not value:
        return None, None
    normalized = value.strip().lower().replace(".", "")
    normalized = re.sub(r"\s*[’']\s*", " ", normalized)
    month_names = {
        "jan": "January", "january": "January", "feb": "February", "february": "February",
        "mar": "March", "march": "March", "apr": "April", "april": "April", "may": "May",
        "jun": "June", "june": "June", "jul": "July", "july": "July", "aug": "August",
        "august": "August", "sep": "September", "sept": "September", "september": "September",
        "oct": "October", "october": "October", "nov": "November", "november": "November",
        "dec": "December", "december": "December",
    }
    match = re.match(r"([a-z]+)[\s/-]+(\d{2,4})$", normalized)
    if match and match.group(1) in month_names:
        year = match.group(2)
        year = f"20{year}" if len(year) == 2 and int(year) < 70 else f"19{year}" if len(year) == 2 else year
        return month_names[match.group(1)], year
    match = re.match(r"(\d{1,2})[/-](\d{4})$", normalized)
    if match and 1 <= int(match.group(1)) <= 12:
        months = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
        return months[int(match.group(1)) - 1], match.group(2)
    if re.fullmatch(r"(?:19|20)\d{2}", normalized):
        return None, normalized
    return None, None


def _display_date(value: str | None, normalized: str | None, month: str | None, year: str | None) -> str | None:
    """Keep the resume's month style while expanding an ambiguous 2-digit year."""
    if not value:
        return None
    raw = value.strip()
    if re.match(r"^[A-Za-z]+\s*[-/]\s*\d{2,4}$", raw):
        value = re.sub(r"\s*[-/]\s*", " ", raw)
        raw = value.strip()
    match = re.match(r"^([A-Za-z]+)\s*[’'\ufffd]?\s*(\d{2,4})$", raw)
    if match and year:
        return f"{match.group(1)} {year}"
    if raw.lower() in {"present", "current"}:
        return raw
    return normalized or raw


def _date_range(line: str) -> re.Match[str] | None:
    return _DATE_RANGE_RE.search(line) or _DATE_RANGE_ALT_RE.search(line)


def _split_organization(value: str) -> tuple[str, str | None]:
    value = value.strip(" |-\u2013\u2014\ufffd")
    parts = [part.strip() for part in re.split(r"\s*/\s*", value) if part.strip()]
    if len(parts) > 1:
        provider = re.compile(r"\b(?:cgi|tata consultancy|tcs|consulting|technologies|inc\.?|llc|ltd)\b", re.I)
        if provider.search(parts[0]):
            return parts[0], " / ".join(parts[1:])
        if provider.search(parts[-1]):
            return parts[-1], " / ".join(parts[:-1])
        return parts[0], " / ".join(parts[1:])
    parenthetical = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", value.strip())
    if parenthetical and parenthetical.group(1).strip():
        first, second = parenthetical.group(1).strip(), parenthetical.group(2).strip()
        # Client-first headers are common in consulting resumes:
        # ``Fannie Mae (CGI Inc.)`` and ``GE Transportation (TCS)``. The
        # service provider is the employer; the named client stays separate.
        if re.search(r"\b(?:cgi|tata consultancy|tcs|consulting|technologies|inc\.?|llc|ltd)\b", second, re.I):
            return second, first
        return first, second
    return value.strip(), None


def _location_only(value: str) -> bool:
    value = value.strip(" |/-\u2013\u2014\ufffd")
    return bool(re.fullmatch(
        r"[A-Za-z][A-Za-z .'-]{1,50},\s*(?:[A-Za-z][A-Za-z .'-]+|[A-Z]{2})(?:\s*,?\s*\d{5}(?:-\d{4})?)?",
        value,
    ))


def _split_organization_location(value: str) -> tuple[str, str | None]:
    """Separate ``Company City, Country /`` from a role header."""
    cleaned = re.sub(r"\s+", " ", value).strip(" |/-\u2013\u2014\ufffd")
    match = re.match(
        r"^(?P<organization>.+?)\s+(?P<city>[A-Za-z][A-Za-z .'-]{1,40}),\s*(?P<country>United States|USA|India|Canada|United Kingdom|UK|Australia|Singapore)\s*$",
        cleaned,
        re.I,
    )
    if match and not _location_only(match.group("organization")) and re.search(r"\b(?:inc\.?|company|services|corp\.?|llc|ltd\.?|consult|transportation|fannie|tata|cgi|wabtec)\b", match.group("organization"), re.I):
        return match.group("organization").strip(), f"{match.group('city').strip()}, {match.group('country').strip()}"
    return cleaned, None


def _experience_heading(lines: list[str], index: int) -> str:
    """Recognize headings split across two PDF text rows."""
    current = _heading(lines[index])
    if index + 1 < len(lines):
        combined = _heading(f"{lines[index]} {lines[index + 1]}")
        if combined in _EXPERIENCE_NOISE_HEADINGS or combined in _ALL_SECTION_HEADINGS:
            return combined
    return current


def _is_experience_noise_heading(lines: list[str], index: int) -> bool:
    current = _heading(lines[index])
    combined = _experience_heading(lines, index)
    return current in _EXPERIENCE_NOISE_HEADINGS or combined in _EXPERIENCE_NOISE_HEADINGS


def _coalesce_certification_lines(values: list[Any]) -> list[str]:
    """Join wrapped certification titles without splitting one credential."""
    result: list[str] = []
    for value in values:
        for part in re.split(r"\s*[|;\n]\s*", str(value or "")):
            item = _clean_bullet(part)
            item = re.sub(r"^(?:aws\s+)?certifications?\s*:\s*", "", item, flags=re.I).strip()
            # Keep an external credential code in its dedicated field rather
            # than making it look like a second certification name.
            item = re.sub(r"\s*\(([A-Z][A-Z0-9]*-[A-Z0-9-]+)\)\s*$", "", item).strip()
            if not item:
                continue
            if result and re.search(r"\b(?:aws\s+certified\s+generative\s+ai|developer)\s*$", result[-1], re.I) and re.match(r"^(?:developer|professional)\b", item, re.I):
                result[-1] = f"{result[-1]} {item}".strip()
            else:
                result.append(item)
    return list(dict.fromkeys(result))


def _certification_issuer(name: str) -> str | None:
    """Return an issuer only when the credential text identifies it explicitly."""
    issuer_patterns = (
        (r"\bAWS\b", "AWS"),
        (r"\bMicrosoft\b|\bAzure\b", "Microsoft"),
        (r"\bGoogle Cloud\b|\bGoogle\b", "Google"),
        (r"\bOracle\b", "Oracle"),
        (r"\bCisco\b", "Cisco"),
        (r"\bKubernetes\b|\bCNCF\b", "Cloud Native Computing Foundation"),
        (r"\bHashiCorp\b|\bTerraform\b", "HashiCorp"),
    )
    for pattern, issuer in issuer_patterns:
        if re.search(pattern, name, re.I):
            return issuer
    return None


def _certification_record(name: str):
    """Build a clean structured credential without guessing absent metadata."""
    from .model_gateway import CertificationRecord

    clean_name = _coalesce_certification_lines([name])
    clean_name = clean_name[0] if clean_name else str(name).strip()
    credential_id = None
    match = re.search(r"\(([A-Z][A-Z0-9]*-[A-Z0-9-]+)\)\s*$", str(name or ""))
    if match:
        credential_id = match.group(1)
    return CertificationRecord(
        name=clean_name,
        issuer=_certification_issuer(clean_name),
        credential_id=credential_id,
    )


def _split_experience_header(role_line: str, organization_line: str | None) -> tuple[str, str, str | None, str | None]:
    """Return title, employer, optional client, optional location from common header forms."""
    role_line = role_line.strip(" |-–—")
    location = None
    organization = organization_line.strip() if organization_line else ""
    if organization:
        organization, location = _split_organization_location(organization)
    if "|" in role_line:
        role_parts = [part.strip() for part in role_line.split("|") if part.strip()]
        title = role_parts[0]
        organization = organization or (role_parts[1] if len(role_parts) > 1 else "")
        role_words = r"developer|engineer|architect|manager|lead|analyst|specialist|associate|programmer|scientist|assistant|consultant|designer|director|officer|administrator|intern|coordinator"
        # ATS exports are inconsistent: some use ``Role | Company`` while
        # others use ``Company | Role``. If only the second segment looks like
        # a title, swap them before splitting company/client information.
        if len(role_parts) >= 2 and not re.search(rf"\b(?:{role_words})\b", role_parts[0], re.I) and re.search(rf"\b(?:{role_words})\b", role_parts[1], re.I):
            title, organization = role_parts[1], role_parts[0]
        if organization and re.match(r"^(?:developer|engineer|architect|manager|lead|analyst|specialist|associate|programmer|scientist|assistant|consultant|designer|director|officer|administrator|intern|coordinator)\s*,\s*", organization, re.I):
            organization = organization.split(",", 1)[1].strip()
        if len(role_parts) > 2:
            location = role_parts[-1]
    else:
        title = role_line
        # Common ATS exports put company/location before a title without a
        # delimiter: ``Tipalti, TX Full Stack Java Developer`` or
        # ``HCL, Bengaluru, India Lead Engineer``. Split only when the suffix
        # looks like a role so project names are not mistaken for employers.
        role_words = r"developer|engineer|architect|manager|lead|analyst|specialist|associate|programmer|scientist|assistant|consultant|designer|director|officer|administrator|intern|coordinator"
        inline = re.match(
            rf"^(?P<org>.+?,\s*(?:[A-Z]{{2}}|India|USA|Canada|United States)(?:\s*,\s*[A-Z]{{2}})?)[ \t]+(?P<title>.+\b(?:{role_words})\b.*)$",
            role_line,
            re.I,
        )
        if inline:
            organization = organization or inline.group("org").strip()
            title = inline.group("title").strip()
            location_match = re.match(r"^(?P<organization>.+?),\s*(?P<location>[A-Z]{2})$", organization)
            if location_match:
                organization = location_match.group("organization").strip()
                location = location_match.group("location").strip()
        elif not organization and "," in role_line and "(" in role_line:
            # ``Technical Architect, Wabtec Corporation (TCS)`` is another
            # frequent layout where the date is on the following location row.
            first, remainder = role_line.split(",", 1)
            if re.search(rf"\b(?:{role_words})\b", first, re.I):
                title, organization = first.strip(), remainder.strip()
        elif not organization and "," in role_line:
            first, remainder = role_line.split(",", 1)
            if re.search(rf"\b(?:{role_words})\b", first, re.I):
                title, organization = first.strip(), remainder.strip()
    if organization and "|" in organization:
        org_parts = [part.strip() for part in organization.split("|") if part.strip()]
        organization = org_parts[0]
        location = location or (org_parts[-1] if len(org_parts) > 1 else None)
    employer, client = _split_organization(organization or "Unknown employer")
    return title.strip(), employer, client, location


def _section_bounds(lines: list[str], starts: set[str], stops: set[str] | None = None) -> tuple[int, int]:
    # A caller may provide a preferred stop set (for example, education also
    # stops at awards), but it must never disable the other top-level headings.
    # The old behavior let Education consume the rest of a resume and turned
    # every later pipe-delimited skills row into an education record.
    stops = (_ALL_SECTION_HEADINGS - starts) | (stops or set())
    start = next((index + 1 for index, line in enumerate(lines) if _heading(line) in starts), None)
    if start is None:
        return 0, 0
    end = len(lines)
    for index in range(start, len(lines)):
        if _heading(lines[index]) in stops:
            end = index
            break
    return start, end


def _parse_structured_experiences(lines: list[str]) -> list[dict]:
    experience_headings = SECTION_HEADINGS["experience"]
    headed_starts = [index + 1 for index, line in enumerate(lines) if _heading(line) in experience_headings]
    if headed_starts:
        # PDF column extraction can place Education/Skills between the current
        # role and a later ``Previous Work Experiences`` block. Parse every
        # experience-headed block and concatenate only those blocks, rather
        # than stopping at the first unrelated heading.
        ranges: list[tuple[int, int]] = []
        for block_start in headed_starts:
            block_end = len(lines)
            for index in range(block_start, len(lines)):
                heading = _heading(lines[index])
                if (heading in (_ALL_SECTION_HEADINGS - experience_headings) or heading in experience_headings and index > block_start or _is_experience_noise_heading(lines, index) and _experience_heading(lines, index) == "other"):
                    block_end = index
                    break
            ranges.append((block_start, block_end))
        section = [line for block_start, block_end in ranges for line in lines[block_start:block_end]]
        unheaded = False
    else:
        # Many student and one-page resumes omit an Experience heading and
        # put role/date headers directly after Skills. Treat the contiguous
        # dated block before Projects/Education as experience, but keep the
        # same conservative date-and-role boundary parser.
        dated_lines = [index for index, line in enumerate(lines) if _date_range(line)]
        if not dated_lines:
            return []
        start = 0
        end = len(lines)
        first_date = dated_lines[0]
        for index in range(first_date + 1, len(lines)):
            heading = _heading(lines[index])
            if heading in {"projects", "education", "academic", "certifications", "training & certifications"}:
                end = index
                break
        section = lines[start:end]
        unheaded = True
    dated = [(index, _date_range(line)) for index, line in enumerate(section)]
    dated = [(index, match) for index, match in dated if match]
    records: list[dict] = []
    for position, (date_index, match) in enumerate(dated):
        next_date_index = dated[position + 1][0] if position + 1 < len(dated) else len(section)
        date_line = section[date_index]
        before_date = date_line[:match.start()].strip(" |-\u2013\u2014\uFFFD()")
        after_date = date_line[match.end():].strip(" |-\u2013\u2014\uFFFD()")
        role_line = before_date
        organization_line = None
        cursor = date_index + 1
        role_words = r"developer|engineer|architect|manager|lead|analyst|specialist|associate|programmer|scientist|assistant|consultant|designer|director|officer|administrator|intern|coordinator"
        if not role_line and "|" not in before_date and date_index > 0:
            role_line = section[date_index - 1]
            cursor = date_index + 1
            if date_index > 1 and section[date_index - 2].lower().startswith("client:"):
                organization_line = re.sub(r"^client:\s*", "", section[date_index - 2], flags=re.I)
        elif "|" not in before_date and after_date and re.search(rf"\b(?:{role_words})\b", after_date, re.I):
            # ``Company, City  Jan'23-Present  Role``.
            organization_line = before_date
            role_line = after_date
            cursor = date_index + 1
        elif "|" not in before_date and not after_date and date_index > 0:
            # Column-oriented resumes commonly put the role on the line above
            # a company/location/date line. If the immediately preceding line
            # is the company, look back one more line for the role.
            previous = section[date_index - 1]
            if re.search(rf"\b(?:{role_words})\b", previous, re.I) and not re.search(rf"\b(?:{role_words})\b", role_line, re.I) and not _is_bullet(previous) and not _is_page_header(previous) and not _location_only(before_date):
                role_line = previous
                organization_line = before_date
                cursor = date_index + 1
            elif "|" in previous and not re.search(rf"\b(?:{role_words})\b", role_line, re.I) and not _is_bullet(previous) and not _is_page_header(previous):
                role_line = previous
                organization_line = None
                cursor = date_index + 1
            elif date_index > 1 and not re.search(rf"\b(?:{role_words})\b", role_line, re.I) and re.search(rf"\b(?:{role_words})\b", section[date_index - 2], re.I) and not _is_bullet(section[date_index - 2]):
                role_line = section[date_index - 2]
                organization_line = previous
                cursor = date_index + 1
            elif "|" in previous and not re.search(rf"\b(?:{role_words})\b", role_line, re.I) and not _location_only(before_date) and not _is_page_header(previous):
                role_line = previous
                organization_line = before_date
                cursor = date_index + 1
            elif unheaded and date_index + 1 < next_date_index:
                candidate = section[date_index + 1]
                if not _date_range(candidate) and not _is_bullet(candidate) and _heading(candidate) not in _ALL_SECTION_HEADINGS:
                    organization_line = candidate
                    cursor = date_index + 2
        elif "|" not in before_date and role_line and not after_date:
            if not unheaded and date_index > 0 and re.search(rf"\b(?:{role_words})\b", role_line, re.I):
                previous = section[date_index - 1]
                if previous.lower().startswith("client location") and date_index > 1:
                    previous = section[date_index - 2]
                if len(previous) <= 70 and not _is_bullet(previous) and _heading(previous) not in _ALL_SECTION_HEADINGS and not _date_range(previous) and re.search(r"[,\u2013\u2014]", previous):
                    organization_line = previous
            if organization_line is None and cursor < next_date_index and "|" not in role_line:
                candidate = section[cursor]
                next_candidate = section[cursor + 1] if cursor + 1 < next_date_index else ""
                if not _date_range(candidate) and _heading(candidate) not in _ALL_SECTION_HEADINGS and not _is_bullet(candidate):
                    if unheaded:
                        # In heading-less resumes the row immediately after an
                        # inline role/date is normally the employer.
                        organization_line = candidate
                        cursor += 1
                    elif re.search(rf"\b(?:{role_words})\b", candidate, re.I):
                        organization_line = before_date
                        role_line = candidate
                        cursor += 1
                    elif next_candidate and re.search(rf"\b(?:{role_words})\b", next_candidate, re.I) and not _is_bullet(next_candidate):
                        # Project/client name, employer, and role can occupy
                        # three consecutive rows before responsibility bullets.
                        organization_line = candidate
                        role_line = next_candidate
                        cursor += 2
                    elif organization_line is None and re.search(rf"\b(?:{role_words})\b", role_line, re.I) and len(candidate) <= 100 and not ("," in role_line and re.search(rf"\b(?:{role_words})\b", role_line, re.I)):
                        # The title/date row may be followed by the employer
                        # on its own row, as in many one-column PDF exports.
                        organization_line = candidate
                        cursor += 1
            if organization_line is None and not unheaded and date_index > 0 and re.search(rf"\b(?:{role_words})\b", role_line, re.I):
                previous = section[date_index - 1]
                if previous.lower().startswith("client location") and date_index > 1:
                    previous = section[date_index - 2]
                if len(previous) <= 70 and not _is_bullet(previous) and _heading(previous) not in _ALL_SECTION_HEADINGS and not _date_range(previous) and re.search(r"[,\u2013\u2014]", previous):
                    organization_line = previous
            if organization_line is None and before_date and re.search(r"(?:/\s*\(?$|,\s*(?:[A-Z]{2}|[A-Z][a-z]+),?\s*$)", before_date) and date_index > 0:
                # Some resumes put the role/company header on the previous
                # line and only location plus dates on this line.
                previous = section[date_index - 1]
                if len(previous) <= 120 and not _is_bullet(previous) and _heading(previous) not in _ALL_SECTION_HEADINGS:
                    if not re.search(rf"\b(?:{role_words})\b", previous, re.I) and date_index > 1:
                        previous = f"{section[date_index - 2]} {previous}".strip()
                    role_line = previous
                    cursor = date_index + 1
        # A page header or a preceding responsibility can sit immediately
        # before the next dated role in PDF text order. If none of the
        # preceding-line heuristics found an employer, consume the first
        # clean row after the date as the organization row. Without this
        # fallback the model's employer value (or the header itself) can
        # leak into the typed profile and the row can be repeated as a bullet.
        inline_role_header = re.match(
            rf"^.+?,\s*(?:[A-Z]{{2}}|India|USA|Canada|United States)(?:\s*,\s*[A-Z]{{2}})?\s+.+\b(?:{role_words})\b.*$",
            role_line,
            re.I,
        )
        if organization_line is None and cursor < next_date_index and "|" not in role_line and not inline_role_header:
            candidate = section[cursor]
            if (
                not _date_range(candidate)
                and not _is_bullet(candidate)
                and not _is_page_header(candidate)
                and _heading(candidate) not in _ALL_SECTION_HEADINGS
                and not _is_experience_noise_heading(section, cursor)
                and not _location_only(candidate)
            ):
                organization_line = candidate
                cursor += 1
        if not role_line:
            continue
        title, employer, client, location = _split_experience_header(role_line, organization_line)
        if not title or title.lower() in _ALL_SECTION_HEADINGS:
            continue
        if location is None and _location_only(before_date):
            location = before_date.strip(" |/-\u2013\u2014\ufffd")
        if location is None and organization_line and "," in organization_line:
            # A plain "Company, City, ST" line is common in DOCX exports.
            parts = [part.strip() for part in organization_line.rsplit(",", 2)]
            if len(parts) == 3:
                location = ", ".join(parts[1:])
        raw_start, raw_end = match.group("start").strip(), match.group("end").strip()
        normalized_start, _ = _date_parts(raw_start)
        normalized_end, _ = _date_parts(raw_end)
        start_month, start_year = _date_components(raw_start)
        end_month, end_year = _date_components(raw_end)
        display_start = _display_date(raw_start, normalized_start, start_month, start_year) or raw_start
        display_end = _display_date(raw_end, normalized_end, end_month, end_year) or raw_end
        project_name = None
        project_summary: list[str] = []
        # Project descriptions are context, not the employer or role. They
        # often wrap across columns, so collect them before responsibility
        # bullets and split the project title at the first narrative sentence.
        if cursor < next_date_index and re.match(r"^project\s+description\s*:", section[cursor], re.I):
            project_lines: list[str] = []
            project_cursor = cursor
            while project_cursor < next_date_index:
                candidate_line = section[project_cursor]
                candidate = _clean_bullet(candidate_line)
                heading = _heading(candidate)
                if heading in {"accomplishments", "responsibilities", "duties", "key responsibilities"} or _is_bullet(candidate_line):
                    break
                project_lines.append(candidate)
                project_cursor += 1
            joined_project = re.sub(r"\s+", " ", " ".join(project_lines)).strip()
            joined_project = re.sub(r"^project\s+description\s*:\s*", "", joined_project, flags=re.I)
            served = re.search(r"\s*(?:[-\u2013\u2014]\s*)?(?=served\s+as\b)", joined_project, re.I)
            if served:
                project_name = joined_project[:served.start()].strip(" :-\u2013\u2014") or None
                project_summary = [re.sub(r"^[\s\-\u2013\u2014]+", "", joined_project[served.start():]).strip()]
            else:
                project_summary = [joined_project] if joined_project else []
            cursor = project_cursor
            if cursor < next_date_index and _heading(section[cursor]) in {"accomplishments", "responsibilities", "duties", "key responsibilities"}:
                cursor += 1

        bullets = []
        noise_tail: list[str] = []
        in_noise = False
        for offset, line in enumerate(section[cursor:next_date_index]):
            cleaned = _clean_bullet(line)
            heading = _heading(cleaned)
            if _is_experience_noise_heading(section, cursor + offset):
                in_noise = True
                continue
            if in_noise and not _is_bullet(line):
                if cleaned:
                    noise_tail.append(cleaned)
                continue
            if in_noise and _is_bullet(line):
                # PDF two-column extraction can place the last continuation of
                # the preceding bullet after a skill-category column.
                if bullets and noise_tail:
                    tail = noise_tail[-1]
                    if tail and tail[:1].islower():
                        bullets[-1] = f"{bullets[-1]} {tail}"
                in_noise = False
                noise_tail = []
            if heading in {"responsibilities", "duties", "accomplishments", "key responsibilities"}:
                continue
            if cleaned.lower().startswith(("environment:", "technical environment:", "technologies:")):
                continue
            if cleaned and not _is_page_header(cleaned) and heading not in _ALL_SECTION_HEADINGS:
                starts_bullet = _is_bullet(line) or (_looks_like_responsibility_start(cleaned) and bool(bullets))
                if starts_bullet or not bullets:
                    bullets.append(cleaned)
                else:
                    # PDF extraction often wraps one bullet over several
                    # physical lines. Keep it as one responsibility instead
                    # of presenting each wrapped line as a separate claim.
                    bullets[-1] = f"{bullets[-1]} {cleaned}"
        organization = employer
        records.append({
            "employer": employer,
            "company": employer,
            "client": client,
            "organization": organization,
            "title": title,
            "location": location,
            "start_date": display_start,
            "end_date": display_end,
            "start_month": start_month,
            "start_year": start_year,
            "end_month": end_month,
            "end_year": end_year,
            "start_date_normalized": normalized_start,
            "end_date_normalized": normalized_end,
            "current": raw_end.lower() in {"present", "current"},
            "project_name": project_name,
            "description": "\n".join(project_summary or bullets) if (project_summary or bullets) else None,
            "bullets": bullets,
            "responsibilities": bullets,
            "raw_date_range": match.group(0).strip(),
        })
    # Some DOCX templates store the narrative column before the visual
    # experience header column. In that layout all four role headers appear
    # together at the end of the extracted text, while each role's bullets
    # appear earlier and are separated by blank paragraphs. Reattach only
    # when there is an unambiguous one-to-one set of empty role records.
    if headed_starts and records and all(not item.get("bullets") for item in records):
        pre_header = lines[: max(headed_starts[0] - 1, 0)]
        groups: list[list[str]] = []
        group: list[str] = []
        for line in pre_header:
            if not line.strip():
                if group:
                    groups.append(group)
                    group = []
                continue
            cleaned = _clean_bullet(line)
            heading = _heading(cleaned)
            if _is_bullet(line):
                group.append(cleaned)
            elif group and heading not in _ALL_SECTION_HEADINGS and not _is_page_header(cleaned):
                group.append(cleaned)
            elif group:
                groups.append(group)
                group = []
        if group:
            groups.append(group)
        if len(groups) >= len(records):
            for record, bullets in zip(records, groups[-len(records):]):
                record["bullets"] = bullets
                record["responsibilities"] = bullets
                record["description"] = "\n".join(bullets) if bullets else None
    return records[:30]


def _parse_structured_education(lines: list[str]) -> list[dict]:
    start, end = _section_bounds(lines, SECTION_HEADINGS["education"], {"awards", "additional information", "volunteering", "languages"})
    if not end:
        return []
    section = lines[start:end]
    records: list[dict] = []
    date_matches = [(index, _date_range(line)) for index, line in enumerate(section)]
    date_matches = [(index, match) for index, match in date_matches if match]
    if date_matches:
        for index, match in date_matches:
            date_line = section[index]
            inline_before = date_line[:match.start()].strip(" |-â€“â€”")
            inline_parts = [part.strip() for part in inline_before.split("|") if part.strip()]
            if len(inline_parts) >= 2:
                institution_index = next(
                    (part_index for part_index, part in enumerate(inline_parts) if re.search(r"university|college|institute|school|academy|\([A-Z]{2,}\)", part, re.I)),
                    len(inline_parts) - 1,
                )
                institution = inline_parts[institution_index]
                academic = [part for part_index, part in enumerate(inline_parts) if part_index != institution_index]
                degree = academic[0] if academic else None
                field = None
                if degree and "," in degree:
                    degree, field = [part.strip() for part in degree.split(",", 1)]
                elif len(academic) > 1:
                    field = academic[1]
                raw_start, raw_end = match.group("start").strip(), match.group("end").strip()
                start_month, start_year = _date_components(raw_start)
                end_month, end_year = _date_components(raw_end)
                records.append({"institution": institution, "degree": degree, "field_of_study": field, "start_date": raw_start, "end_date": raw_end, "start_month": start_month, "start_year": start_year, "end_month": end_month, "end_year": end_year})
                continue
            education_marker = max((marker for marker, item in enumerate(section[:index]) if _heading(item) == "education"), default=-1)
            preceding = [
                _clean_bullet(item)
                for item in section[max(education_marker + 1, index - 5):index]
                if _clean_bullet(item) and _heading(_clean_bullet(item)) not in _ALL_SECTION_HEADINGS
            ]
            institution_index = next((i for i, item in enumerate(preceding) if re.search(r"university|college|institute|school|academy|\([A-Z]{2,}\)", item, re.I)), len(preceding) - 1)
            institution = preceding[institution_index] if preceding else ""
            remaining = preceding[:institution_index]
            degree = remaining[0] if remaining else None
            field = remaining[1] if len(remaining) > 1 else None
            raw_start, raw_end = match.group("start").strip(), match.group("end").strip()
            start_month, start_year = _date_components(raw_start)
            end_month, end_year = _date_components(raw_end)
            records.append({"institution": institution, "degree": degree, "field_of_study": field, "start_date": raw_start, "end_date": raw_end, "start_month": start_month, "start_year": start_year, "end_month": end_month, "end_year": end_year})
    else:
        for line in section:
            parts = [part.strip() for part in line.split("|") if part.strip()]
            if len(parts) >= 2:
                records.append({"institution": parts[-1], "degree": parts[0], "field_of_study": parts[1] if len(parts) > 2 else None, "start_date": None, "end_date": None})
    return records[:20]


def _parse_structured_education_better(lines: list[str]) -> list[dict]:
    """Parse education without treating later skills/awards rows as degrees."""
    start, end = _section_bounds(lines, SECTION_HEADINGS["education"], {"awards", "additional information", "volunteering", "languages"})
    if not end:
        return []
    section = lines[start:end]
    institution_re = re.compile(r"university|college|institute|school|academy|university", re.I)
    degree_re = re.compile(r"bachelor|master|ph\.d|doctorate|associate|degree|diploma|b\.?tech|m\.?tech|m\.?s\.?|m\.?b\.?a\.?|b\.?s\.?|b\.?e\.?", re.I)
    compact_degree_re = re.compile(
        r"\b(?:b\.?\s*tech|m\.?\s*tech|b\.?\s*e\.?|m\.?\s*s\.?|m\.?\s*b\.?\s*a\.?|"
        r"bachelor(?:\s+of\s+[A-Za-z &]+)?|master(?:\s+of\s+[A-Za-z &]+)?|ph\.?d|doctorate|diploma)\b",
        re.I,
    )
    records: list[dict] = []
    date_matches = [(index, _date_range(line)) for index, line in enumerate(section)]
    date_matches = [(index, match) for index, match in date_matches if match]

    def make_record(institution: str | None, degree: str | None, field: str | None, match: re.Match[str] | None) -> dict | None:
        institution = re.sub(r"\s+", " ", (institution or "").strip(" ,|"))
        degree = re.sub(r"\s+", " ", (degree or "").strip(" ,|")) or None
        field = re.sub(r"\s+", " ", (field or "").strip(" ,|")) or None
        if not institution and not degree:
            return None
        item: dict[str, Any] = {"institution": institution, "degree": degree, "field_of_study": field, "start_date": None, "end_date": None}
        if match:
            item["start_date"], item["end_date"] = match.group("start").strip(), match.group("end").strip()
            item["start_month"], item["start_year"] = _date_components(item["start_date"])
            item["end_month"], item["end_year"] = _date_components(item["end_date"])
        return item

    for position, (index, match) in enumerate(date_matches):
        next_index = date_matches[position + 1][0] if position + 1 < len(date_matches) else len(section)
        line = section[index]
        prefix = line[:match.start()].strip(" |-\u2013\u2014\uFFFD")
        institution = None
        degree = None
        field = None
        if "|" in prefix:
            parts = [part.strip() for part in prefix.split("|") if part.strip()]
            institution_index = next((i for i, part in enumerate(parts) if institution_re.search(part)), len(parts) - 1)
            institution = parts[institution_index] if parts else None
            academic = [part for i, part in enumerate(parts) if i != institution_index]
            degree = academic[0] if academic else None
            field = academic[1] if len(academic) > 1 else None
            if degree and not field and "," in degree:
                degree, field = [part.strip() for part in degree.split(",", 1)]
        elif prefix:
            if institution_re.search(prefix):
                compact_degree = compact_degree_re.search(prefix)
                after_degree = prefix[compact_degree.end():].lstrip(" ,)") if compact_degree else ""
                # A common one-line export is ``Field (B.Tech) University``.
                # Keep the degree, field, and institution separate instead of
                # putting the entire line into the institution field.
                if compact_degree and institution_re.search(after_degree):
                    remainder = after_degree.strip(" ,")
                    # DOCX exports commonly place the field before the school:
                    # ``Bachelor of Technology, Computer Science & Engineering
                    # - Shri Mata Vaishno Devi University (SMVDU)``.  The
                    # institution must not absorb the field of study.
                    separator = re.split(r"\s+[-\u2013\u2014]\s+|\s*,\s*", remainder, maxsplit=1)
                    if len(separator) == 2 and institution_re.search(separator[1]):
                        field = separator[0].strip(" ,") or None
                        institution = separator[1].strip(" ,")
                    else:
                        institution = remainder
                    degree = compact_degree.group(0).strip(" ,()")
                    field = field or prefix[:compact_degree.start()].strip(" ,()") or None
                else:
                    institution = prefix
                    following = [item for item in section[index + 1:next_index] if item and _heading(item) not in _ALL_SECTION_HEADINGS]
                    degree_line = next((item for item in following if degree_re.search(item)), None)
                    degree = degree_line
                    if degree and re.search(r"\s+in\s+", degree, re.I):
                        degree, field = re.split(r"\s+in\s+", degree, maxsplit=1, flags=re.I)
            else:
                degree = prefix if degree_re.search(prefix) else None
                following = [item for item in section[index + 1:next_index] if item and _heading(item) not in _ALL_SECTION_HEADINGS]
                institution = next((item for item in following if institution_re.search(item)), None)
        if not institution:
            preceding = [item for item in section[max(0, index - 4):index] if item and _heading(item) not in _ALL_SECTION_HEADINGS]
            institution_index = next((i for i in range(len(preceding) - 1, -1, -1) if institution_re.search(preceding[i])), None)
            institution = preceding[institution_index] if institution_index is not None else None
            if not degree:
                degree = next((item for item in preceding if degree_re.search(item)), None)
            if not field and institution_index is not None:
                academic = [item for i, item in enumerate(preceding[:institution_index]) if item != degree]
                field = academic[-1] if academic else None
        record = make_record(institution, degree, field, match)
        if record:
            records.append(record)

    if not date_matches:
        for line in section:
            clean = _clean_bullet(line)
            if not degree_re.search(clean):
                continue
            institution = None
            degree = clean
            field = None
            from_match = re.search(r"\s+from\s+(.+?)(?:,\s*\d{4}|\.?$)", clean, re.I)
            if from_match:
                institution = from_match.group(1).strip(" ,")
                degree = clean[:from_match.start()].strip(" ,")
            else:
                institution = next((part.strip() for part in re.split(r"\s{2,}|\s+-\s+", clean) if institution_re.search(part)), None)
            record = make_record(institution, degree, field, None)
            if record and not any(item["institution"] == record["institution"] and item["degree"] == record["degree"] for item in records):
                records.append(record)
    return records[:20]


def _structured_profile(text: str):
    from packages.agents.page_analysis import detect_language

    from .model_gateway import EducationRecord, ExperienceRecord, ResumeProfile

    lines = _resume_lines(text, preserve_blank=True)
    email = re.search(r"(?<![\w.-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", text, re.I)
    phone = re.search(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)", text)
    linkedin = re.search(r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_%.-]+/?", text, re.I)
    github = re.search(r"(?:https?://)?(?:www\.)?github\.com/[A-Za-z0-9_.-]+/?", text, re.I)
    name = next((line for line in lines[:8] if 2 <= len(line.split()) <= 5 and re.fullmatch(r"[A-Za-z' .-]+", line) and _heading(line) not in _ALL_SECTION_HEADINGS), None)
    if not name:
        name = next((line for line in lines if 2 <= len(line.split()) <= 3 and re.fullmatch(r"[A-Z][A-Z' .-]+", line) and _heading(line) not in _ALL_SECTION_HEADINGS), None)
    if not name and lines:
        # PDF text extraction often places the name and email on one physical
        # line. Keep only the contact-free prefix instead of losing the name
        # because the entire line contains an address and phone number.
        email_on_line = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\b", lines[0], re.I)
        candidate = lines[0][:email_on_line.start()] if email_on_line else lines[0]
        if email_on_line:
            local_part = re.escape(email_on_line.group(0).split("@", 1)[0])
            candidate = re.sub(rf"{local_part}\s*$", "", candidate, flags=re.I)
            if len(candidate.split()) == 1:
                local = email_on_line.group(0).split("@", 1)[0].replace(".", "").replace("_", "").replace("-", "")
                marker = candidate.replace(" ", "").lower()
                marker_index = local.find(marker)
                tail = local[marker_index + len(marker):] if marker_index >= 0 else ""
                if tail and local.casefold().startswith(tail.casefold()) and len(tail) >= 3:
                    candidate = f"{candidate.strip()} {tail}"
        candidate = re.sub(r"[|,:;].*$", "", candidate).strip()
        if 2 <= len(candidate.split()) <= 5 and re.fullmatch(r"[A-Za-z' .-]+", candidate):
            name = candidate
    city = region = country = None
    # Only accept a postal/contact location or an explicitly recognized state
    # code. Skill phrases such as ``Bedrock Knowledge Bases, Prompt`` are not
    # locations, even though they look like comma-separated place names.
    state_codes = {
        "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
    }
    address_pattern = re.compile(r"\b(?P<city>[A-Za-z][A-Za-z .'-]{1,50}),\s*(?P<region>[A-Z]{2})(?:\s*,?\s*\d{5}(?:-\d{4})?)?\b")
    address_match = next((match for match in address_pattern.finditer(text) if match.group("region") in state_codes), None)
    if address_match:
        city = address_match.group("city").strip()
        region = address_match.group("region").strip()
        country = "United States"
    experiences = [ExperienceRecord.model_validate(item) for item in _parse_structured_experiences(lines)]
    education = [EducationRecord.model_validate(item) for item in _parse_structured_education_better(lines)]
    found_skills = [skill for skill in CORE_SKILL_CATALOG if re.search(rf"(?<![A-Za-z0-9]){re.escape(skill)}(?![A-Za-z0-9])", text, re.I)][:30]
    summary_start, summary_end = _section_bounds(lines, SECTION_HEADINGS["summary"])
    summary = _normalize_summary(" ".join(lines[summary_start:summary_end])) if summary_end else None
    if not summary:
        first_bullet = next((index for index, line in enumerate(lines) if _is_bullet(line)), len(lines))
        leading_paragraphs = [line for line in lines[:first_bullet] if line.strip() and len(line.split()) >= 15 and _heading(line) not in _ALL_SECTION_HEADINGS]
        if leading_paragraphs:
            summary = _normalize_summary(" ".join(leading_paragraphs))
    cert_start, cert_end = _section_bounds(
        lines,
        {"certifications", "certifications & education", "training & certifications", "training and certifications"},
        {"education", "awards", "accomplishment", "academic"},
    )
    certification_lines: list[str] = []
    if cert_end:
        for line in lines[cert_start:cert_end]:
            cleaned = _clean_bullet(line)
            if not cleaned or _heading(cleaned) in _ALL_SECTION_HEADINGS:
                continue
            if re.search(r"certified|certificate|professional|green belt|itil|aws\s", cleaned, re.I) or _heading(lines[cert_start - 1]) in {"training & certifications", "training and certifications"}:
                certification_lines.append(cleaned)
    certifications = _coalesce_certification_lines(certification_lines)
    raw_certification_items = [
        part.strip()
        for line in certification_lines
        for part in re.split(r"\s*[|;\n]\s*", line)
        if part.strip()
    ]
    raw_by_name = {
        clean.casefold(): raw
        for raw in raw_certification_items
        for clean in _coalesce_certification_lines([raw])
    }
    additional: dict[str, object] = {}
    for section_name, section_titles in {
        "career impact": {"career impact"},
        "awards": {"awards", "awards & recognition", "awards and recognition"},
        "other": {"other"},
        "selected genai architecture outcomes": {"selected genai architecture outcomes"},
        "core ai architecture skills": {"core ai architecture skills"},
        "core technologies": {"core technologies", "core technology & architecture expertise"},
        "technical expertise": {"technical expertise"},
    }.items():
        section_start, section_end = _section_bounds(lines, section_titles)
        if section_end:
            values = [_clean_bullet(line) for line in lines[section_start:section_end] if _clean_bullet(line)]
            if values:
                label = "Awards" if section_name == "other" and any(re.search(r"award|winner|performer|rank", value, re.I) for value in values) else section_name.title()
                additional[label] = values
    return ResumeProfile(
        source_language=detect_language(text),
        full_name=name,
        email=email.group(0) if email else None,
        phone=phone.group(0) if phone else None,
        city=city,
        region=region,
        country=country,
        linkedin=linkedin.group(0) if linkedin else None,
        github=github.group(0) if github else None,
        professional_summary=summary,
        skills=found_skills,
        experiences=experiences,
        education=education,
        certifications=list(dict.fromkeys(certifications)),
        certification_records=[_certification_record(raw_by_name.get(item.casefold(), item)) for item in dict.fromkeys(certifications)],
        additional_sections=additional,
    )


def _attribute_template(key: str) -> str:
    return re.sub(r"\.\d+(?=\.)", "[]", key)


def _render_attribute_value(value: Any) -> str | None:
    if value is None or value is False:
        return "false" if value is False else None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (list, tuple)):
        values = [str(item).strip() for item in value if str(item).strip()]
        return "\n".join(values) if values else None
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def complete_attribute_inventory(profile: "ResumeProfile", structural_profile: "ResumeProfile" | None = None) -> "ResumeProfile":
    """Complete the model response against the golden field catalog.

    Model output is retained, but deterministic structured records fill gaps
    and every non-repeatable catalog field receives an explicit absent or
    candidate-only state. This makes the review UI and future ATS mapping
    operate on a stable contract rather than whatever fields a model happened
    to mention.
    """
    from packages.domain.resume_attributes import (
        GOLDEN_ATTRIBUTE_CATALOG_VERSION,
        GOLDEN_RESUME_ATTRIBUTES,
    )

    from .model_gateway import ResumeAttributeRecord

    specs = {item["key"]: item for item in GOLDEN_RESUME_ATTRIBUTES}
    records: list[ResumeAttributeRecord] = []
    found: set[str] = set()

    def add(
        key: str,
        value: Any,
        *,
        status: str = "found",
        confidence: float = 1.0,
        evidence: str | None = None,
        source_section: str | None = None,
        source_text: str | None = None,
        repeat_index: int | None = None,
    ) -> None:
        if "[]" in key and repeat_index is not None:
            key = key.replace("[]", f".{repeat_index}")
        template = _attribute_template(key)
        spec = specs.get(template)
        if spec is None:
            return
        rendered = value
        if status == "found" and (value is None or value == [] or value == {} or value == ""):
            return
        if spec["source_policy"] == "candidate_only" and status == "found":
            status = "candidate_only"
            rendered = None
        if key in found and status != "ambiguous":
            return
        if status != "absent":
            records[:] = [item for item in records if not (item.field_key == key and item.status == "absent")]
        if status != "absent":
            found.add(key)
        records.append(
            ResumeAttributeRecord(
                field_key=key,
                label=spec["label"],
                value=rendered,
                status=status,
                confidence=max(0.0, min(1.0, confidence)),
                evidence=evidence,
                source_section=source_section,
                source_text=source_text,
                repeat_index=repeat_index,
            )
        )

    # Retain model-supplied evidence first for semantic fields, but do not let
    # a model attribute override the deterministic record boundaries below.
    # This is the guard that prevents a model-emitted project sentence from
    # surviving under experience.N.employer after the typed profile was fixed.
    structural_fields = {
        "employer", "company", "client", "organization", "title", "role", "location",
        "start_date", "end_date", "start_month", "start_year", "end_month", "end_year",
        "start_date_normalized", "end_date_normalized", "date_range", "current",
        "description", "responsibilities", "bullets", "institution", "degree",
        "field_of_study", "major",
    }
    for item in profile.attributes:
        match = re.match(r"^(experience|education)\.\d+\.(.+)$", item.field_key)
        if match and match.group(2) in structural_fields:
            continue
        add(
            item.field_key,
            item.value,
            status=item.status,
            confidence=item.confidence,
            evidence=item.evidence,
            source_section=item.source_section,
            source_text=item.source_text,
            repeat_index=item.repeat_index,
        )

    source = structural_profile or profile
    scalar_values = {
        "identity.full_name": source.full_name,
        "contact.email": source.email,
        "contact.phone": source.phone,
        "location.city": source.city,
        "location.region": source.region,
        "location.country": source.country,
        "links.linkedin": source.linkedin,
        "links.github": source.github,
        "links.portfolio": source.portfolio,
        "profile.summary": source.professional_summary,
        "skills": source.skills,
    }
    for key, value in scalar_values.items():
        add(key, value, source_section="resume", source_text=_render_attribute_value(value))
    if source.full_name:
        parts = source.full_name.split()
        add("identity.first_name", parts[0], source_section="resume")
        if len(parts) > 1:
            add("identity.last_name", parts[-1], source_section="resume")

    for index, experience in enumerate(source.experiences, 1):
        values = {
            "employer": experience.employer,
            "company": experience.company or experience.employer,
            "client": experience.client,
            "organization": experience.organization,
            "title": experience.title,
            "role": experience.title,
            "location": experience.location,
            "start_date": experience.start_date,
            "end_date": experience.end_date,
            "start_month": experience.start_month,
            "start_year": experience.start_year,
            "end_month": experience.end_month,
            "end_year": experience.end_year,
            "start_date_normalized": experience.start_date_normalized,
            "end_date_normalized": experience.end_date_normalized,
            "date_range": experience.raw_date_range,
            "current": experience.current,
            "description": experience.description,
            "responsibilities": experience.responsibilities or experience.bullets,
            "accomplishments": experience.accomplishments,
            "technologies": experience.technologies,
            "skills": experience.skills,
            "department": experience.department,
            "employment_type": experience.employment_type,
            "work_model": experience.work_model,
            "employer_url": experience.employer_url,
            "project_name": experience.project_name,
        }
        for field, value in values.items():
            add(f"experience.{index}.{field}", value, repeat_index=index, source_section="professional experience")

    for index, education in enumerate(source.education, 1):
        values = {
            "institution": education.institution,
            "institution_url": education.institution_url,
            "degree": education.degree,
            "degree_level": education.degree_level,
            "field_of_study": education.field_of_study,
            "major": education.major,
            "minor": education.minor,
            "concentration": education.concentration,
            "start_date": education.start_date,
            "end_date": education.end_date,
            "start_month": education.start_month,
            "start_year": education.start_year,
            "end_month": education.end_month,
            "end_year": education.end_year,
            "current": education.current,
            "location": education.location,
            "gpa": education.gpa,
            "honors": education.honors,
            "coursework": education.coursework,
            "thesis": education.thesis,
        }
        for field, value in values.items():
            add(f"education.{index}.{field}", value, repeat_index=index, source_section="education")

    certification_records = source.certification_records
    if not certification_records:
        from .model_gateway import CertificationRecord

        certification_records = [CertificationRecord(name=item) for item in source.certifications]
    for index, certification in enumerate(certification_records, 1):
        values = {
            "name": certification.name,
            "issuer": certification.issuer,
            "issue_date": certification.issue_date,
            "expiration_date": certification.expiration_date,
            "credential_id": certification.credential_id,
            "credential_url": certification.credential_url,
            "status": certification.status,
            "skills": certification.skills,
        }
        for field, value in values.items():
            add(f"certification.{index}.{field}", value, repeat_index=index, source_section="certifications")

    for index, project in enumerate(source.projects, 1):
        values = {
            "name": project.name,
            "role": project.role,
            "organization": project.organization,
            "client": project.client,
            "start_date": project.start_date,
            "end_date": project.end_date,
            "summary": project.summary,
            "responsibilities": project.responsibilities,
            "accomplishments": project.accomplishments,
            "technologies": project.technologies,
            "url": project.url,
            "repository_url": project.repository_url,
            "outcomes": project.outcomes,
            "team_size": project.team_size,
        }
        for field, value in values.items():
            add(f"project.{index}.{field}", value, repeat_index=index, source_section="projects")

    for index, skill in enumerate(source.skills, 1):
        add(f"skill.{index}.name", skill, repeat_index=index, source_section="skills")

    repeat_counts = {
        "experience": len(source.experiences),
        "education": len(source.education),
        "certification": len(certification_records),
        "project": len(source.projects),
        "skill": len(source.skills),
    }
    for spec in GOLDEN_RESUME_ATTRIBUTES:
        if spec["repeatable"]:
            group = spec["key"].split("[]", 1)[0].rstrip(".")
            for index in range(1, repeat_counts.get(group, 0) + 1):
                concrete_key = spec["key"].replace("[]", f".{index}")
                if any(item.field_key == concrete_key for item in records):
                    continue
                status = "candidate_only" if spec["source_policy"] == "candidate_only" else "absent"
                records.append(ResumeAttributeRecord(field_key=concrete_key, label=spec["label"], status=status, repeat_index=index))
            continue
        if spec["key"] in found or any(item.field_key == spec["key"] for item in records):
            continue
        status = "candidate_only" if spec["source_policy"] == "candidate_only" else "absent"
        records.append(ResumeAttributeRecord(field_key=spec["key"], label=spec["label"], status=status))
    data = profile.model_dump(mode="python")
    data["catalog_version"] = GOLDEN_ATTRIBUTE_CATALOG_VERSION
    data["attributes"] = [item.model_dump(mode="python") for item in records]
    return type(profile).model_validate(data)


def structured_resume_profile(text: str):
    """Return a layout-aware profile used to validate and repair model extraction."""
    return _structured_profile(text)


def _normalize_summary(value: Any) -> str | None:
    """Turn PDF line wrapping into one readable candidate-facing paragraph."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text or None


def _dedupe_resume_text(value: Any) -> Any:
    """Remove repeated bullet/line content without changing the evidence wording."""
    if isinstance(value, list):
        values = value
    elif isinstance(value, str):
        values = value.splitlines()
    else:
        return value
    result = []
    seen = set()
    for item in values:
        text = re.sub(r"\s+", " ", str(item or "")).strip()
        marker = text.casefold()
        if text and marker not in seen:
            seen.add(marker)
            result.append(text)
    return result if isinstance(value, list) else "\n".join(result)


def _normalize_experience_text_fields(experience: dict[str, Any]) -> None:
    for field in ("description", "responsibilities", "bullets", "accomplishments", "outcomes"):
        if experience.get(field):
            experience[field] = _dedupe_resume_text(experience[field])


def _normalize_skill_values(values: list[Any], limit: int = 30) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    blocked = {"skills", "technical skills", "core competencies", "source text", "category", "evidence"}
    pending = list(values)
    for value in pending:
        if value is None:
            continue
        if isinstance(value, dict):
            pending.append(value.get("name") or value.get("skill") or value.get("value"))
            continue
        if isinstance(value, list):
            pending.extend(value)
            continue
        raw_text = str(value).strip()
        if raw_text.startswith(("{", "[")) and len(raw_text) < 5000:
            try:
                parsed = json.loads(raw_text)
            except (ValueError, TypeError):
                try:
                    parsed = ast.literal_eval(raw_text)
                except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                    parsed = None
            if isinstance(parsed, (dict, list)):
                pending.append(parsed)
                continue
            # A malformed provider object is metadata, not a candidate skill.
            if "name" in raw_text.lower() and "category" in raw_text.lower():
                continue
        if re.match(r"^\s*(?:skill\s+)?(?:category|source\s*text|source\s*section|evidence)\s*:", raw_text, re.I):
            continue
        raw_text = re.sub(r"^\s*(?:name|skill)\s*:\s*", "", raw_text, flags=re.I)
        metadata = re.search(r"(?:\s*[([{,;|]\s*|\s+)(?:skill\s+)?(?:category|source\s*text|source\s*section|evidence)\s*:", raw_text, re.I)
        if metadata:
            raw_text = raw_text[:metadata.start()]
        parts = re.split(r"\s*[,;|\n]\s*", raw_text)
        for part in parts:
            item = re.sub(r"\s+", " ", part).strip(" .:-()[]")
            if not item or item.casefold() in blocked or len(item) > 80:
                continue
            if any(marker in item.casefold() for marker in ("source text", "source_section", "skill category")):
                continue
            marker = item.casefold()
            if marker not in seen:
                seen.add(marker)
                result.append(item)
            if len(result) >= limit:
                return result
    return result


def _merge_additional_sections(structural: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    """Merge named resume sections without retaining provider wrapper noise."""
    result: dict[str, Any] = {}
    names: dict[str, str] = {}

    def add(name: Any, value: Any) -> None:
        title = re.sub(r"\s+", " ", str(name or "")).strip()
        if not title:
            return
        marker = title.casefold()
        canonical = names.setdefault(marker, title)
        if canonical not in result:
            result[canonical] = [] if isinstance(value, list) else value
            return
        existing = result[canonical]
        if isinstance(existing, list) and isinstance(value, list):
            result[canonical] = list(dict.fromkeys([*existing, *value]))
        elif isinstance(existing, str) and isinstance(value, str) and value not in existing:
            result[canonical] = f"{existing}\n{value}".strip()

    for name, value in (structural or {}).items():
        add(name, value)
    for name, value in (model or {}).items():
        if str(name).casefold() == "items":
            entries = value if isinstance(value, list) else [value]
            for item in entries:
                if isinstance(item, dict) and (item.get("name") or item.get("section")):
                    add(item.get("name") or item.get("section"), item.get("content") or item.get("value") or item.get("items") or "")
                else:
                    add("Additional resume information", item)
            continue
        add(name, value)
    return {
        name: value
        for name, value in result.items()
        if not (value is None or value == "" or value == [] or value == {} or (isinstance(value, str) and not value.strip()))
    }


def merge_resume_profiles(model_profile: "ResumeProfile", structural_profile: "ResumeProfile") -> "ResumeProfile":
    """Use deterministic headings/dates as an integrity check around model output."""
    data = model_profile.model_dump(mode="python")
    structural = structural_profile.model_dump(mode="python")
    for field in ("source_language", "full_name", "email", "phone", "city", "region", "country", "linkedin", "github", "portfolio"):
        if structural.get(field):
            data[field] = structural[field]
    # Preserve the resume's own summary when the document contains one. It is
    # candidate-authored source material and should be shown verbatim (apart
    # from PDF line-wrap normalization). Use the model draft only when the
    # resume has no usable summary section.
    model_summary = _normalize_summary(data.get("professional_summary"))
    structural_summary = _normalize_summary(structural.get("professional_summary"))
    if structural_summary and len(structural_summary.split()) >= 4 and not re.fullmatch(r"(?:summary|professional summary|not found|unknown)", structural_summary, re.I):
        data["professional_summary"] = structural_summary
    elif model_summary and len(model_summary.split()) >= 18 and not re.fullmatch(r"(?:summary|professional summary|not found|unknown)", model_summary, re.I):
        data["professional_summary"] = model_summary
    data["skills"] = _normalize_skill_values([*(structural.get("skills") or []), *(data.get("skills") or [])])
    for experience in data.get("experiences") or []:
        _normalize_experience_text_fields(experience)
    for experience in structural.get("experiences") or []:
        _normalize_experience_text_fields(experience)
    if structural.get("experiences") and (len(structural["experiences"]) != len(data.get("experiences") or []) or any(not item.get("start_date") or not item.get("title") for item in data.get("experiences") or [])):
        data["experiences"] = structural["experiences"]
    elif structural.get("experiences"):
        repaired = []
        for index, item in enumerate(structural["experiences"]):
            model_item = (data.get("experiences") or [])[index]
            merged = dict(model_item)
            for field in ("employer", "company", "client", "organization", "title", "location", "start_date", "end_date", "start_month", "start_year", "end_month", "end_year", "start_date_normalized", "end_date_normalized", "current", "raw_date_range", "project_name"):
                if item.get(field):
                    merged[field] = item[field]
            if item.get("bullets"):
                merged["bullets"] = item["bullets"]
                merged["responsibilities"] = item["bullets"]
            if item.get("description"):
                merged["description"] = item["description"]
            repaired.append(merged)
        data["experiences"] = repaired
    if structural.get("education") and not data.get("education"):
        data["education"] = structural["education"]
    data["certifications"] = _coalesce_certification_lines([*(structural.get("certifications") or []), *(data.get("certifications") or [])])
    # Deterministic records come first: they preserve the exact credential
    # boundaries and explicit issuer evidence. Model records can still add
    # metadata (dates, URLs, skills) without replacing those boundaries.
    record_sources = [*(structural.get("certification_records") or []), *(data.get("certification_records") or [])]
    records_by_name: dict[str, dict[str, Any]] = {}
    for record in record_sources:
        record = dict(record)
        for name in _coalesce_certification_lines([record.get("name")]):
            name = name.strip()
            if name:
                item = dict(record)
                item["name"] = name
                if not item.get("issuer"):
                    item["issuer"] = _certification_issuer(name)
                if not item.get("credential_id"):
                    credential_match = re.search(r"\(([A-Z][A-Z0-9]*-[A-Z0-9-]+)\)\s*$", str(record.get("name") or ""))
                    if credential_match:
                        item["credential_id"] = credential_match.group(1)
                existing = records_by_name.setdefault(name.casefold(), item)
                if existing is not item:
                    for field, value in item.items():
                        if value not in (None, "", []):
                            existing.setdefault(field, value)
                    if not existing.get("issuer"):
                        existing["issuer"] = item.get("issuer") or _certification_issuer(name)
    data["certification_records"] = [records_by_name.get(name.casefold(), {"name": name}) for name in data["certifications"]]
    if structural.get("education"):
        model_education = data.get("education") or []
        merged_education = []
        for index, item in enumerate(structural["education"]):
            merged = dict(model_education[index]) if index < len(model_education) else {}
            for field in ("institution", "degree", "field_of_study", "start_date", "end_date", "start_month", "start_year", "end_month", "end_year"):
                if item.get(field):
                    merged[field] = item[field]
            merged_education.append(merged)
        data["education"] = merged_education if len(merged_education) >= len(model_education) else model_education
    data["additional_sections"] = _merge_additional_sections(
        structural.get("additional_sections") or {},
        data.get("additional_sections") or {},
    )
    return type(model_profile).model_validate(data)


class ResumeParseError(ValueError):
    pass


class ScannedDocumentError(ResumeParseError):
    pass


class ScannedPDFError(ScannedDocumentError):
    pass


def extract_resume_text(filename: str, content_type: str, data: bytes) -> str:
    if not data:
        raise ResumeParseError("The uploaded resume is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise ResumeParseError("Resume exceeds the 10 MB local upload limit.")
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".pdf" or content_type == "application/pdf":
            reader = PdfReader(io.BytesIO(data))
            if len(reader.pages) > 50:
                raise ResumeParseError("Resume PDF exceeds the 50-page safety limit.")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        elif (suffix == ".docx" or content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document") and not data.startswith(b"PK"):
            # Some Word exports are legacy binary .doc files with a .docx
            # filename. Read them through the same safe compatibility path.
            text = _extract_legacy_doc_text(filename, data)
        elif suffix == ".docx" or content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            document = Document(io.BytesIO(data))
            parts = []
            for paragraph in document.paragraphs:
                value = paragraph.text
                style_name = getattr(paragraph.style, "name", "") if paragraph.style else ""
                if value.strip() and "list bullet" in style_name.lower() and not re.match(r"^[\s•▪●◦⁃\-]", value):
                    value = f"• {value}"
                parts.append(value)
            for table in document.tables:
                parts.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
            text = "\n".join(parts)
        elif suffix == ".doc" or content_type == "application/msword":
            # Legacy binary Word documents are not ZIP/DOCX files. On
            # Windows, use Word's read-only automation API when available;
            # never enable macros, update links, or save/modify the source.
            text = _extract_legacy_doc_text(filename, data)
        elif suffix in {".txt", ".md", ".markdown"} or content_type in {"text/plain", "text/markdown"}:
            text = data.decode("utf-8-sig", errors="replace")
        elif suffix in {".html", ".htm"} or content_type == "text/html":
            # Treat uploaded markup as untrusted data; scripts/styles are not
            # resume content and must never reach a model.
            html_text = data.decode("utf-8-sig", errors="replace")
            html_text = re.sub(r"<\s*(script|style|noscript)\b[^>]*>.*?<\s*/\s*\1\s*>", " ", html_text, flags=re.I | re.S)
            text = unescape(re.sub(r"<[^>]+>", "\n", html_text))
        elif suffix == ".json" or content_type == "application/json":
            parsed = json.loads(data.decode("utf-8-sig", errors="replace"))
            text = json.dumps(parsed, ensure_ascii=False, indent=2)
        elif suffix == ".rtf" or content_type == "application/rtf":
            # Support common text-only RTF exports while failing safely for
            # complex embedded objects.
            rtf = data.decode("latin-1", errors="replace")
            text = re.sub(r"\\'[0-9a-fA-F]{2}|\\[a-zA-Z]+-?\d*\s?|[{}]", "", rtf)
        elif suffix in {".png", ".jpg", ".jpeg", ".webp", ".avif"} or content_type.startswith("image/"):
            # Image bytes are never interpreted locally; the configured OCR
            # provider is the only path that may inspect them.
            text = ""
        else:
            raise ResumeParseError("Only PDF, DOC, DOCX, TXT, Markdown, HTML, JSON, RTF, and image resumes are supported locally.")
    except ResumeParseError:
        raise
    except Exception as exc:
        raise ResumeParseError(f"The resume could not be read: {exc}") from exc
    # PDF/Word decoders sometimes emit U+FFFD where a resume used an en dash
    # or a curly apostrophe. It is an extraction artifact, so keep the words
    # separate and let the date parser normalize values such as ``June�23``
    # into ``June 23`` instead of displaying or persisting the replacement
    # glyph as candidate data.
    text = text.replace("\x00", "").replace("\ufffd", " ").replace("ï¿½", " ")
    text = "\n".join(line.strip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_TEXT_CHARS]
    if len(text) < 20:
        if suffix == ".pdf" or content_type == "application/pdf":
            raise ScannedPDFError("This PDF has no extractable text and requires OCR.")
        if suffix in {".png", ".jpg", ".jpeg", ".webp", ".avif"} or content_type.startswith("image/"):
            raise ScannedDocumentError("This image has no extractable text and requires OCR.")
        if suffix == ".docx" or content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            raise ScannedDocumentError("This DOCX has no extractable text and requires OCR.")
        raise ResumeParseError("The resume contains too little extractable text. A text extraction or OCR path is required.")
    return text


def _extract_legacy_doc_text(filename: str, data: bytes) -> str:
    """Extract text from a legacy binary .doc without altering the file.

    Word automation is intentionally an optional Windows capability. Linux or
    headless deployments should install a quarantined converter such as
    LibreOffice/antiword, or convert legacy files before upload. The parser
    returns a clear error rather than treating binary bytes as resume text.
    """
    temporary_path: str | None = None
    word = document = None
    try:
        import win32com.client  # type: ignore[import-not-found]

        with tempfile.NamedTemporaryFile(prefix="nextrole-", suffix=".doc", delete=False) as handle:
            handle.write(data)
            temporary_path = handle.name
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        # 3 = msoAutomationSecurityForceDisable. This is defensive even
        # though the document is opened read-only and never executed/saved.
        try:
            word.AutomationSecurity = 3
        except Exception:
            pass
        document = word.Documents.Open(
            temporary_path,
            ReadOnly=True,
            AddToRecentFiles=False,
            ConfirmConversions=False,
            NoEncodingDialog=True,
        )
        return str(document.Content.Text or "")
    except ImportError as exc:
        raise ResumeParseError(
            f"Legacy .doc resume '{Path(filename).name}' requires Microsoft Word automation or a DOC converter."
        ) from exc
    except Exception as exc:
        raise ResumeParseError(
            f"Legacy .doc resume '{Path(filename).name}' could not be read safely: {type(exc).__name__}. Convert it to DOCX or PDF and retry."
        ) from exc
    finally:
        if document is not None:
            try:
                document.Close(False)
            except Exception:
                pass
        if word is not None:
            try:
                word.Quit()
            except Exception:
                pass
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass


def _section(text: str, names: set[str]) -> str | None:
    lines = [line.strip() for line in text.splitlines()]
    all_headings = set().union(*SECTION_HEADINGS.values())
    start = None
    selected: list[str] = []
    for line in lines:
        normalized = re.sub(r"[^a-z ]", "", line.lower()).strip()
        if normalized in names:
            start = True
            continue
        if start and normalized in all_headings:
            break
        if start:
            selected.append(line)
    value = "\n".join(selected).strip()
    return value[:5000] if value else None


def _entries(section: str | None) -> list[str]:
    if not section:
        return []
    blocks = [re.sub(r"\n{2,}", "\n", block).strip() for block in re.split(r"\n\s*\n", section) if block.strip()]
    if len(blocks) > 1:
        return blocks[:20]
    # Some DOCX resumes omit blank paragraphs. Start a new entry around each subsequent date range.
    lines = [line.strip() for line in section.splitlines() if line.strip()]
    date_pattern = re.compile(r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{4}|\b(?:19|20)\d{2}\s*[-–—]\s*(?:present|current|(?:19|20)\d{2})", re.I)
    date_indexes = [index for index, line in enumerate(lines) if date_pattern.search(line)]
    if len(date_indexes) <= 1:
        return ["\n".join(lines)] if lines else []
    starts = [0]
    for index in date_indexes[1:]:
        starts.append(max(starts[-1] + 1, index - 2))
    result = []
    for position, start in enumerate(starts):
        end = starts[position + 1] if position + 1 < len(starts) else len(lines)
        value = "\n".join(lines[start:end]).strip()
        if value:
            result.append(value)
    return result[:20]


def propose_resume_facts(text: str) -> list[dict[str, str]]:
    proposals: list[dict[str, str]] = []
    seen: set[str] = set()
    structured = None
    try:
        structured = structured_resume_profile(text)
    except Exception:
        # The conservative regex facts below remain available for unusual
        # layouts even if the richer structural pass cannot form a profile.
        structured = None

    def add(key: str, label: str, value: str | None):
        value = value.strip() if value else ""
        if value and key not in seen:
            seen.add(key)
            proposals.append({"key": key, "label": label, "value": value})

    email = re.search(r"(?<![\w.-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w.-])", text, re.I)
    phone = re.search(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)", text)
    linkedin = re.search(r"https?://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_%.-]+/?", text, re.I)
    github = re.search(r"https?://(?:www\.)?github\.com/[A-Za-z0-9_.-]+/?", text, re.I)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    name = None
    for line in lines[:8]:
        candidate = re.sub(r"\s+", " ", line)
        if 2 <= len(candidate.split()) <= 5 and len(candidate) <= 80 and re.fullmatch(r"[A-Za-zÀ-ÖØ-öø-ÿ' .-]+", candidate):
            if candidate.lower() not in set().union(*SECTION_HEADINGS.values()):
                name = candidate
                break
    if name:
        parts = name.split()
        add("identity.full_name", "Full name", name)
        add("identity.first_name", "First name", parts[0])
        add("identity.last_name", "Last name", parts[-1])
    add("contact.email", "Email", email.group(0) if email else None)
    add("contact.phone", "Phone", phone.group(0) if phone else None)
    add("links.linkedin", "LinkedIn", linkedin.group(0) if linkedin else None)
    add("links.github", "GitHub", github.group(0) if github else None)

    found_skills = []
    for skill in SKILL_CATALOG:
        pattern = rf"(?<![A-Za-z0-9]){re.escape(skill)}(?![A-Za-z0-9])"
        if re.search(pattern, text, re.I):
            found_skills.append(skill)
    add("skills", "Skills evidenced by resume", ", ".join(found_skills))
    add("resume.summary", "Professional summary", structured.professional_summary if structured else _section(text, SECTION_HEADINGS["summary"]))
    if structured and structured.experiences:
        for index, experience in enumerate(structured.experiences, 1):
            organization = experience.organization or experience.employer
            date_range = experience.raw_date_range or " - ".join(item for item in (experience.start_date, experience.end_date) if item)
            location = experience.location if experience.location and experience.location not in organization else None
            entry = "\n".join(item for item in (experience.title, date_range, organization, location, experience.description) if item)
            add(f"experience.{index}", f"Experience {index}", entry)
    else:
        for index, entry in enumerate(_entries(_section(text, SECTION_HEADINGS["experience"])), 1):
            add(f"experience.{index}", f"Experience {index}", entry)
    if structured and structured.education:
        for index, education in enumerate(structured.education, 1):
            entry = "\n".join(item for item in (education.degree, education.field_of_study, education.institution, education.start_date and f"{education.start_date} - {education.end_date}" if education.start_date and education.end_date else None) if item)
            add(f"education.{index}", f"Education {index}", entry)
    else:
        for index, entry in enumerate(_entries(_section(text, SECTION_HEADINGS["education"])), 1):
            add(f"education.{index}", f"Education {index}", entry)
    return proposals


def proposals_from_ai_profile(profile: "ResumeProfile") -> list[dict[str, str]]:
    """Create one canonical editable fact per semantic resume field.

    The structured profile deliberately keeps aliases such as ``company`` and
    ``employer`` plus date components for ATS mapping. Candidate-facing facts
    are different: aliases and derived date parts must not appear as separate
    editable values when they repeat the same resume field.
    """
    proposals: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(key: str, label: str, value: Any) -> None:
        rendered = str(value).strip() if value is not None else ""
        marker = (key, rendered)
        if rendered and marker not in seen:
            seen.add(marker)
            proposals.append({"key": key, "label": label, "value": rendered})

    add("identity.full_name", "Full name", profile.full_name)
    if profile.full_name:
        names = profile.full_name.split()
        add("identity.first_name", "First name", names[0])
        add("identity.last_name", "Last name", names[-1])
    add("contact.email", "Email", profile.email)
    phone = profile.phone
    if phone:
        digits = re.sub(r"\D", "", phone)
        if len(digits) == 10:
            phone = f"+1{digits}"
        elif len(digits) == 11 and digits.startswith("1"):
            phone = f"+{digits}"
    add("contact.phone", "Phone", phone)
    add("location.city", "City", profile.city)
    add("location.region", "State or region", profile.region)
    add("location.country", "Country", profile.country)
    add("links.linkedin", "LinkedIn", profile.linkedin)
    add("links.github", "GitHub", profile.github)
    add("links.portfolio", "Portfolio", profile.portfolio)
    add("profile.summary", "Professional summary", profile.professional_summary)
    add("skills", "Skills evidenced by resume", ", ".join(profile.skills))

    for index, experience in enumerate(profile.experiences, 1):
        prefix = f"experience.{index}"
        responsibilities = "\n".join(experience.responsibilities or experience.bullets)
        add(f"{prefix}.employer", f"Experience {index} - Company", experience.employer or experience.company or experience.organization)
        add(f"{prefix}.client", f"Experience {index} - Client", experience.client)
        add(f"{prefix}.title", f"Experience {index} - Role", experience.title)
        add(f"{prefix}.location", f"Experience {index} - Location", experience.location)
        add(f"{prefix}.start_date", f"Experience {index} - Start date", experience.start_date)
        add(f"{prefix}.end_date", f"Experience {index} - End date", "Present" if experience.current else experience.end_date)
        add(f"{prefix}.current", f"Experience {index} - Current role", "true" if experience.current else None)
        add(f"{prefix}.description", f"Experience {index} - Responsibilities", responsibilities)

    for index, education in enumerate(profile.education, 1):
        prefix = f"education.{index}"
        add(f"{prefix}.institution", f"Education {index} - Institution", education.institution)
        add(f"{prefix}.degree", f"Education {index} - Degree", education.degree)
        add(f"{prefix}.field", f"Education {index} - Field of study", education.field_of_study or education.major)
        add(f"{prefix}.start_date", f"Education {index} - Start date", education.start_date)
        add(f"{prefix}.end_date", f"Education {index} - End date", education.end_date)
        add(f"{prefix}.current", f"Education {index} - Currently enrolled", "true" if education.current else None)

    add("certifications", "Certifications", ", ".join(profile.certifications))

    from packages.domain.resume_attributes import GOLDEN_RESUME_ATTRIBUTES

    catalog_labels = {item["key"]: item["label"] for item in GOLDEN_RESUME_ATTRIBUTES}
    hidden_aliases = {
        "experience": {"company", "organization", "role", "start_month", "start_year", "end_month", "end_year", "start_date_normalized", "end_date_normalized", "date_range", "description", "responsibilities", "bullets"},
        "education": {"field_of_study", "major", "start_month", "start_year", "end_month", "end_year"},
    }
    for attribute in complete_attribute_inventory(profile).attributes:
        if attribute.status != "found" or attribute.value is None:
            continue
        match = re.match(r"^(experience|education)\.(\d+)\.(.+)$", attribute.field_key)
        if attribute.field_key.startswith("skill."):
            continue
        if match and match.group(3) in hidden_aliases[match.group(1)]:
            continue
        template = _attribute_template(attribute.field_key)
        if template not in catalog_labels:
            continue
        rendered = _render_attribute_value(attribute.value)
        if rendered:
            add(attribute.field_key, catalog_labels[template], rendered)

    used_keys: set[str] = set()
    for section, value in profile.additional_sections.items():
        slug = re.sub(r"[^a-z0-9]+", ".", section.lower()).strip(".")[:80] or "section"
        key = f"profile.additional.{slug}"
        suffix = 2
        while key in used_keys:
            key = f"profile.additional.{slug}.{suffix}"
            suffix += 1
        used_keys.add(key)
        rendered = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        add(key, section[:160] or "Additional resume information", rendered[:5000])
    return proposals


def _legacy_proposals_from_ai_profile(profile: "ResumeProfile") -> list[dict[str, str]]:
    proposals: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def add(key: str, label: str, value: str | None):
        rendered = str(value).strip() if value is not None else ""
        marker = (key, rendered)
        if rendered and marker not in seen:
            seen.add(marker)
            proposals.append({"key": key, "label": label, "value": rendered})

    add("identity.full_name", "Full name", profile.full_name)
    if profile.full_name:
        names = profile.full_name.split()
        add("identity.first_name", "First name", names[0])
        add("identity.last_name", "Last name", names[-1])
    add("contact.email", "Email", profile.email)
    phone = profile.phone
    if phone:
        digits = re.sub(r"\D", "", phone)
        if len(digits) == 10:
            phone = f"+1{digits}"
        elif len(digits) == 11 and digits.startswith("1"):
            phone = f"+{digits}"
    add("contact.phone", "Phone", phone)
    add("location.city", "City", profile.city)
    add("location.region", "State or region", profile.region)
    add("location.country", "Country", profile.country)
    add("links.linkedin", "LinkedIn", profile.linkedin)
    add("links.github", "GitHub", profile.github)
    add("links.portfolio", "Portfolio", profile.portfolio)
    add("profile.summary", "Professional summary", profile.professional_summary)
    add("skills", "Skills evidenced by resume", ", ".join(profile.skills))
    for index, experience in enumerate(profile.experiences, 1):
        prefix = f"experience.{index}"
        add(f"{prefix}.employer", f"Experience {index} — employer", experience.employer)
        add(f"{prefix}.company", f"Experience {index} — company", experience.company or experience.employer)
        add(f"{prefix}.client", f"Experience {index} — client", experience.client)
        add(f"{prefix}.organization", f"Experience {index} — source organization", experience.organization)
        add(f"{prefix}.title", f"Experience {index} — title", experience.title)
        add(f"{prefix}.role", f"Experience {index} — role", experience.title)
        add(f"{prefix}.location", f"Experience {index} — location", experience.location)
        add(f"{prefix}.start_date", f"Experience {index} — start date", experience.start_date)
        add(f"{prefix}.end_date", f"Experience {index} — end date", "Present" if experience.current else experience.end_date)
        add(f"{prefix}.start_month", f"Experience {index} — start month", experience.start_month)
        add(f"{prefix}.start_year", f"Experience {index} — start year", experience.start_year)
        add(f"{prefix}.end_month", f"Experience {index} — end month", experience.end_month)
        add(f"{prefix}.end_year", f"Experience {index} — end year", experience.end_year)
        add(f"{prefix}.start_date_normalized", f"Experience {index} — normalized start date", experience.start_date_normalized)
        add(f"{prefix}.end_date_normalized", f"Experience {index} — normalized end date", "Present" if experience.current and not experience.end_date_normalized else experience.end_date_normalized)
        add(f"{prefix}.date_range", f"Experience {index} — date range", experience.raw_date_range)
        add(f"{prefix}.description", f"Experience {index} — description", experience.description)
        if experience.bullets:
            add(f"{prefix}.bullets", f"Experience {index} — responsibilities", "\n".join(experience.bullets))
    for index, education in enumerate(profile.education, 1):
        prefix = f"education.{index}"
        add(f"{prefix}.institution", f"Education {index} — institution", education.institution)
        add(f"{prefix}.degree", f"Education {index} — degree", education.degree)
        add(f"{prefix}.field", f"Education {index} — field of study", education.field_of_study)
        add(f"{prefix}.start_date", f"Education {index} — start date", education.start_date)
        add(f"{prefix}.end_date", f"Education {index} — end date", education.end_date)
        add(f"{prefix}.start_month", f"Education {index} — start month", education.start_month)
        add(f"{prefix}.start_year", f"Education {index} — start year", education.start_year)
        add(f"{prefix}.end_month", f"Education {index} — end month", education.end_month)
        add(f"{prefix}.end_year", f"Education {index} — end year", education.end_year)
    add("certifications", "Certifications", ", ".join(profile.certifications))
    catalog_labels = {}
    from packages.domain.resume_attributes import GOLDEN_RESUME_ATTRIBUTES

    for item in GOLDEN_RESUME_ATTRIBUTES:
        catalog_labels[item["key"]] = item["label"]
    for attribute in complete_attribute_inventory(profile).attributes:
        if attribute.status != "found" or attribute.value is None:
            continue
        template = _attribute_template(attribute.field_key)
        if template not in catalog_labels:
            continue
        rendered = _render_attribute_value(attribute.value)
        if rendered:
            add(attribute.field_key, catalog_labels[template], rendered)
    used_keys: set[str] = set()
    for section, value in profile.additional_sections.items():
        slug = re.sub(r"[^a-z0-9]+", ".", section.lower()).strip(".")[:80] or "section"
        key = f"profile.additional.{slug}"
        suffix = 2
        while key in used_keys:
            key = f"profile.additional.{slug}.{suffix}"
            suffix += 1
        used_keys.add(key)
        rendered = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        add(key, section[:160] or "Additional resume information", rendered[:5000])
    return proposals
