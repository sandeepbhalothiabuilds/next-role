"""Vendor-neutral resume/application attribute catalog.

The catalog is intentionally broader than any one ATS.  Resume extraction may
populate only attributes directly supported by the document; candidate-only
attributes stay unresolved until the user supplies and approves them.
"""

from __future__ import annotations

from typing import Any

GOLDEN_ATTRIBUTE_CATALOG_VERSION = "2026-09-30"


def _field(
    key: str,
    label: str,
    value_type: str = "string",
    *,
    repeatable: bool = False,
    source_policy: str = "resume_explicit",
    aliases: tuple[str, ...] = (),
) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "value_type": value_type,
        "repeatable": repeatable,
        "source_policy": source_policy,
        "aliases": list(aliases),
    }


_IDENTITY = [
    _field("identity.full_name", "Full name", aliases=("name", "legal name")),
    _field("identity.first_name", "First name", aliases=("given name",)),
    _field("identity.middle_name", "Middle name", source_policy="candidate_only", aliases=("middle initial",)),
    _field("identity.last_name", "Last name", aliases=("family name", "surname")),
    _field("identity.preferred_name", "Preferred name", source_policy="candidate_only", aliases=("chosen name",)),
    _field("identity.suffix", "Name suffix", aliases=("Jr", "III")),
    _field("identity.pronouns", "Pronouns", source_policy="candidate_only"),
    _field("identity.name_pronunciation", "Name pronunciation", source_policy="candidate_only"),
    _field("identity.date_of_birth", "Date of birth", "date", source_policy="candidate_only"),
    _field("identity.nationality", "Nationality", source_policy="candidate_only"),
    _field("identity.citizenship", "Citizenship", source_policy="candidate_only"),
]

_CONTACT = [
    _field("contact.email", "Primary email", aliases=("email address",)),
    _field("contact.secondary_email", "Secondary email"),
    _field("contact.phone", "Primary phone", aliases=("mobile", "telephone")),
    _field("contact.secondary_phone", "Secondary phone"),
    _field("contact.country_phone_code", "Phone country code"),
    _field("contact.phone_type", "Phone type", source_policy="candidate_only"),
    _field("address.line1", "Address line 1", source_policy="candidate_only"),
    _field("address.line2", "Address line 2", source_policy="candidate_only"),
    _field("location.city", "City", aliases=("home city", "current city")),
    _field("location.region", "State or region", aliases=("state", "province")),
    _field("location.postal_code", "Postal or ZIP code", source_policy="candidate_only"),
    _field("location.country", "Country", aliases=("country of residence",)),
    _field("location.time_zone", "Time zone", source_policy="candidate_only"),
    _field("location.latitude", "Latitude", "number", source_policy="candidate_only"),
    _field("location.longitude", "Longitude", "number", source_policy="candidate_only"),
]

_LINKS = [
    _field("links.linkedin", "LinkedIn URL", aliases=("linkedin profile",)),
    _field("links.github", "GitHub URL", aliases=("github profile",)),
    _field("links.portfolio", "Portfolio URL", aliases=("personal site", "website")),
    _field("links.personal_website", "Personal website"),
    _field("links.stackoverflow", "Stack Overflow URL"),
    _field("links.kaggle", "Kaggle URL"),
    _field("links.google_scholar", "Google Scholar URL"),
    _field("links.twitter", "Twitter or X URL"),
    _field("links.behance", "Behance URL"),
    _field("links.dribbble", "Dribbble URL"),
    _field("links.medium", "Medium URL"),
    _field("links.youtube", "YouTube URL"),
    _field("links.vimeo", "Vimeo URL"),
]

_PROFILE = [
    _field("skills", "Skills", "list", aliases=("technical skills", "competencies")),
    _field("profile.headline", "Professional headline", aliases=("title", "tagline")),
    _field("profile.summary", "Professional summary", aliases=("profile", "about me")),
    _field("profile.objective", "Career objective"),
    _field("profile.total_experience_years", "Total years of experience", "number"),
    _field("profile.total_experience_months", "Total months of experience", "number"),
    _field("profile.primary_industry", "Primary industry"),
    _field("profile.specialties", "Professional specialties", "list"),
    _field("profile.work_authorization", "Work authorization", source_policy="candidate_only"),
    _field("profile.sponsorship_required", "Sponsorship required", "boolean", source_policy="candidate_only"),
    _field("profile.security_clearance", "Security clearance", source_policy="candidate_only"),
    _field("profile.notice_period", "Notice period", source_policy="candidate_only"),
    _field("profile.availability_date", "Availability date", "date", source_policy="candidate_only"),
    _field("profile.relocation_preference", "Relocation preference", source_policy="candidate_only"),
    _field("profile.remote_preference", "Remote/work model preference", source_policy="candidate_only"),
    _field("profile.salary_expectation", "Salary expectation", source_policy="candidate_only"),
]

_EXPERIENCE = [
    _field("experience[].employer", "Employer", repeatable=True, aliases=("company", "organization")),
    _field("experience[].company", "Company", repeatable=True, aliases=("employer", "company name")),
    _field("experience[].legal_employer", "Legal employer", repeatable=True),
    _field("experience[].client", "Client", repeatable=True, aliases=("account", "customer")),
    _field("experience[].organization", "Source organization line", repeatable=True),
    _field("experience[].title", "Role/title", repeatable=True, aliases=("position", "job title")),
    _field("experience[].role", "Role", repeatable=True, aliases=("position", "job title", "title")),
    _field("experience[].normalized_title", "Normalized role/title", repeatable=True),
    _field("experience[].department", "Department", repeatable=True),
    _field("experience[].employment_type", "Employment type", repeatable=True),
    _field("experience[].work_model", "Work model", repeatable=True),
    _field("experience[].location", "Work location", repeatable=True),
    _field("experience[].city", "Work city", repeatable=True),
    _field("experience[].region", "Work region", repeatable=True),
    _field("experience[].country", "Work country", repeatable=True),
    _field("experience[].start_date", "Start date", "date", repeatable=True),
    _field("experience[].end_date", "End date", "date", repeatable=True),
    _field("experience[].start_month", "Start month", repeatable=True),
    _field("experience[].start_year", "Start year", "number", repeatable=True),
    _field("experience[].end_month", "End month", repeatable=True),
    _field("experience[].end_year", "End year", "number", repeatable=True),
    _field("experience[].start_date_normalized", "Normalized start date", "date", repeatable=True),
    _field("experience[].end_date_normalized", "Normalized end date", "date", repeatable=True),
    _field("experience[].date_range", "Original date range", repeatable=True),
    _field("experience[].current", "Current role", "boolean", repeatable=True),
    _field("experience[].description", "Role description", repeatable=True),
    _field("experience[].responsibilities", "Responsibilities", "list", repeatable=True),
    _field("experience[].accomplishments", "Accomplishments", "list", repeatable=True),
    _field("experience[].technologies", "Technologies used", "list", repeatable=True),
    _field("experience[].skills", "Skills used", "list", repeatable=True),
    _field("experience[].industry", "Employer industry", repeatable=True),
    _field("experience[].team_size", "Team size", "number", repeatable=True),
    _field("experience[].manager", "Manager", repeatable=True),
    _field("experience[].reason_for_leaving", "Reason for leaving", repeatable=True, source_policy="candidate_only"),
    _field("experience[].employer_url", "Employer URL", repeatable=True),
    _field("experience[].project_name", "Project name", repeatable=True),
    _field("experience[].project_url", "Project URL", repeatable=True),
    _field("experience[].source_section", "Resume source section", repeatable=True),
]

_EDUCATION = [
    _field("education[].institution", "Institution/school", repeatable=True, aliases=("university", "college")),
    _field("education[].institution_url", "Institution URL", repeatable=True),
    _field("education[].degree", "Degree", repeatable=True, aliases=("degree type",)),
    _field("education[].degree_level", "Degree level", repeatable=True),
    _field("education[].field_of_study", "Field of study", repeatable=True, aliases=("major", "discipline")),
    _field("education[].major", "Major", repeatable=True),
    _field("education[].minor", "Minor", repeatable=True),
    _field("education[].concentration", "Concentration", repeatable=True),
    _field("education[].start_date", "Education start date", "date", repeatable=True),
    _field("education[].end_date", "Education end date", "date", repeatable=True),
    _field("education[].start_month", "Education start month", repeatable=True),
    _field("education[].start_year", "Education start year", "number", repeatable=True),
    _field("education[].end_month", "Education end month", repeatable=True),
    _field("education[].end_year", "Education end year", "number", repeatable=True),
    _field("education[].current", "Currently enrolled", "boolean", repeatable=True),
    _field("education[].location", "Institution location", repeatable=True),
    _field("education[].gpa", "GPA", repeatable=True),
    _field("education[].honors", "Honors", "list", repeatable=True),
    _field("education[].coursework", "Coursework", "list", repeatable=True),
    _field("education[].thesis", "Thesis/dissertation", repeatable=True),
    _field("education[].accreditation", "Accreditation", repeatable=True),
]

_CERTIFICATIONS = [
    _field("certification[].name", "Certification name", repeatable=True),
    _field("certification[].issuer", "Certification issuer", repeatable=True),
    _field("certification[].issue_date", "Certification issue date", "date", repeatable=True),
    _field("certification[].expiration_date", "Certification expiration date", "date", repeatable=True),
    _field("certification[].credential_id", "Credential ID", repeatable=True),
    _field("certification[].credential_url", "Credential URL", repeatable=True),
    _field("certification[].status", "Certification status", repeatable=True),
    _field("certification[].skills", "Certification skills", "list", repeatable=True),
]

_SKILLS = [
    _field("skill[].name", "Skill name", repeatable=True),
    _field("skill[].category", "Skill category", repeatable=True),
    _field("skill[].level", "Skill level", repeatable=True),
    _field("skill[].years", "Years using skill", "number", repeatable=True),
    _field("skill[].last_used", "Last used date", "date", repeatable=True),
    _field("skill[].evidence", "Skill evidence", repeatable=True),
    _field("skill[].tools", "Related tools", "list", repeatable=True),
    _field("skill[].source_section", "Skill source section", repeatable=True),
]

_PROJECTS = [
    _field("project[].name", "Project name", repeatable=True),
    _field("project[].role", "Project role", repeatable=True),
    _field("project[].organization", "Project organization", repeatable=True),
    _field("project[].client", "Project client", repeatable=True),
    _field("project[].start_date", "Project start date", "date", repeatable=True),
    _field("project[].end_date", "Project end date", "date", repeatable=True),
    _field("project[].summary", "Project summary", repeatable=True),
    _field("project[].responsibilities", "Project responsibilities", "list", repeatable=True),
    _field("project[].accomplishments", "Project accomplishments", "list", repeatable=True),
    _field("project[].technologies", "Project technologies", "list", repeatable=True),
    _field("project[].url", "Project URL", repeatable=True),
    _field("project[].repository_url", "Project repository URL", repeatable=True),
    _field("project[].outcomes", "Project outcomes", "list", repeatable=True),
    _field("project[].team_size", "Project team size", "number", repeatable=True),
]

_OTHER = [
    _field("award[].title", "Award title", repeatable=True),
    _field("award[].issuer", "Award issuer", repeatable=True),
    _field("award[].date", "Award date", "date", repeatable=True),
    _field("award[].summary", "Award summary", repeatable=True),
    _field("award[].url", "Award URL", repeatable=True),
    _field("award[].level", "Award level", repeatable=True),
    _field("publication[].title", "Publication title", repeatable=True),
    _field("publication[].publisher", "Publication publisher", repeatable=True),
    _field("publication[].date", "Publication date", "date", repeatable=True),
    _field("publication[].url", "Publication URL", repeatable=True),
    _field("publication[].summary", "Publication summary", repeatable=True),
    _field("publication[].authors", "Publication authors", "list", repeatable=True),
    _field("volunteer[].organization", "Volunteer organization", repeatable=True),
    _field("volunteer[].role", "Volunteer role", repeatable=True),
    _field("volunteer[].start_date", "Volunteer start date", "date", repeatable=True),
    _field("volunteer[].end_date", "Volunteer end date", "date", repeatable=True),
    _field("volunteer[].summary", "Volunteer summary", repeatable=True),
    _field("volunteer[].location", "Volunteer location", repeatable=True),
    _field("volunteer[].url", "Volunteer URL", repeatable=True),
    _field("language[].name", "Language", repeatable=True),
    _field("language[].proficiency", "Language proficiency", repeatable=True),
    _field("language[].reading", "Language reading proficiency", repeatable=True),
    _field("language[].writing", "Language writing proficiency", repeatable=True),
    _field("language[].speaking", "Language speaking proficiency", repeatable=True),
    _field("membership[].organization", "Professional membership", repeatable=True),
    _field("membership[].role", "Membership role", repeatable=True),
    _field("membership[].start_date", "Membership start date", "date", repeatable=True),
    _field("patent[].title", "Patent title", repeatable=True),
    _field("patent[].number", "Patent number", repeatable=True),
    _field("patent[].date", "Patent date", "date", repeatable=True),
    _field("presentation[].title", "Presentation title", repeatable=True),
    _field("presentation[].event", "Presentation event", repeatable=True),
    _field("presentation[].date", "Presentation date", "date", repeatable=True),
    _field("course[].name", "Additional course/training", repeatable=True),
    _field("course[].provider", "Course/training provider", repeatable=True),
    _field("course[].date", "Course/training date", "date", repeatable=True),
    _field("military.service", "Military service", source_policy="candidate_only"),
    _field("military.branch", "Military branch", source_policy="candidate_only"),
    _field("military.rank", "Military rank", source_policy="candidate_only"),
    _field("references.available", "References available", "boolean", source_policy="candidate_only"),
    _field("references.details", "Reference details", "list", source_policy="candidate_only"),
    _field("preferences.work_model", "Preferred work model", source_policy="candidate_only"),
    _field("preferences.preferred_locations", "Preferred locations", "list", source_policy="candidate_only"),
    _field("preferences.travel_percentage", "Travel percentage", source_policy="candidate_only"),
    _field("preferences.salary", "Salary preference", source_policy="candidate_only"),
    _field("preferences.start_date", "Preferred start date", "date", source_policy="candidate_only"),
    _field("preferences.relocation", "Relocation preference", source_policy="candidate_only"),
    _field("preferences.sponsorship", "Sponsorship preference", source_policy="candidate_only"),
    _field("protected.disability", "Disability status", source_policy="candidate_only"),
    _field("protected.veteran", "Veteran status", source_policy="candidate_only"),
    _field("protected.gender", "Gender", source_policy="candidate_only"),
    _field("protected.race_ethnicity", "Race/ethnicity", source_policy="candidate_only"),
    _field("protected.lgbtq", "LGBTQ+ status", source_policy="candidate_only"),
]


GOLDEN_RESUME_ATTRIBUTES: tuple[dict[str, Any], ...] = tuple(
    _IDENTITY + _CONTACT + _LINKS + _PROFILE + _EXPERIENCE + _EDUCATION + _CERTIFICATIONS + _SKILLS + _PROJECTS + _OTHER
)


def catalog_for_prompt() -> list[dict[str, Any]]:
    """Return JSON-safe specs, keeping model prompt construction centralized."""
    return [dict(item, aliases=list(item["aliases"])) for item in GOLDEN_RESUME_ATTRIBUTES]


def catalog_keys() -> set[str]:
    return {item["key"] for item in GOLDEN_RESUME_ATTRIBUTES}
