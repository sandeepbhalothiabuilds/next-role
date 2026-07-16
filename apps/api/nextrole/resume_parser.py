from __future__ import annotations

import io
import re
from pathlib import Path
from typing import TYPE_CHECKING

from docx import Document
from pypdf import PdfReader

if TYPE_CHECKING:
    from .model_gateway import ResumeProfile


MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 500_000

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
    "summary": {"summary", "professional summary", "profile", "objective"},
    "experience": {"experience", "professional experience", "work experience", "employment"},
    "education": {"education", "academic background"},
    "skills": {"skills", "technical skills", "core competencies", "technologies"},
}


class ResumeParseError(ValueError):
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
        elif suffix == ".docx" or content_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            document = Document(io.BytesIO(data))
            parts = [paragraph.text for paragraph in document.paragraphs]
            for table in document.tables:
                parts.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
            text = "\n".join(parts)
        elif suffix == ".txt" or content_type == "text/plain":
            text = data.decode("utf-8-sig", errors="replace")
        else:
            raise ResumeParseError("Only PDF, DOCX, and TXT resumes are supported locally.")
    except ResumeParseError:
        raise
    except Exception as exc:
        raise ResumeParseError(f"The resume could not be read: {exc}") from exc
    text = "\n".join(line.strip() for line in text.replace("\x00", "").splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_TEXT_CHARS]
    if len(text) < 20:
        raise ResumeParseError("The resume contains too little extractable text. A scanned PDF may require OCR.")
    return text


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
    add("resume.summary", "Professional summary", _section(text, SECTION_HEADINGS["summary"]))
    for index, entry in enumerate(_entries(_section(text, SECTION_HEADINGS["experience"])), 1):
        add(f"experience.{index}", f"Experience {index}", entry)
    for index, entry in enumerate(_entries(_section(text, SECTION_HEADINGS["education"])), 1):
        add(f"education.{index}", f"Education {index}", entry)
    return proposals


def proposals_from_ai_profile(profile: "ResumeProfile") -> list[dict[str, str]]:
    proposals: list[dict[str, str]] = []

    def add(key: str, label: str, value: str | None):
        if value and str(value).strip():
            proposals.append({"key": key, "label": label, "value": str(value).strip()})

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
    add("resume.summary", "Professional summary", profile.professional_summary)
    add("skills", "Skills evidenced by resume", ", ".join(profile.skills))
    for index, experience in enumerate(profile.experiences, 1):
        prefix = f"experience.{index}"
        add(f"{prefix}.employer", f"Experience {index} — employer", experience.employer)
        add(f"{prefix}.title", f"Experience {index} — title", experience.title)
        add(f"{prefix}.location", f"Experience {index} — location", experience.location)
        add(f"{prefix}.start_date", f"Experience {index} — start date", experience.start_date)
        add(f"{prefix}.end_date", f"Experience {index} — end date", "Present" if experience.current else experience.end_date)
        add(f"{prefix}.description", f"Experience {index} — description", experience.description)
    for index, education in enumerate(profile.education, 1):
        prefix = f"education.{index}"
        add(f"{prefix}.institution", f"Education {index} — institution", education.institution)
        add(f"{prefix}.degree", f"Education {index} — degree", education.degree)
        add(f"{prefix}.field", f"Education {index} — field of study", education.field_of_study)
        add(f"{prefix}.start_date", f"Education {index} — start date", education.start_date)
        add(f"{prefix}.end_date", f"Education {index} — end date", education.end_date)
    add("certifications", "Certifications", ", ".join(profile.certifications))
    return proposals
