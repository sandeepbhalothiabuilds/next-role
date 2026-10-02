from io import BytesIO

import pytest
from pypdf import PdfWriter

from apps.api.nextrole.main import profile_intake_agent
from apps.api.nextrole.model_gateway import ExperienceRecord, GatewayError, ResumeProfile
from apps.api.nextrole.resume_parser import (
    ScannedDocumentError,
    ScannedPDFError,
    _normalize_skill_values,
    extract_resume_text,
    proposals_from_ai_profile,
    propose_resume_facts,
    structured_resume_profile,
)
from packages.agents.profile_intake import CandidateProfileIntakeAgent
from packages.agents.resume_validation import validate_and_repair_resume
from packages.domain.resume_attributes import GOLDEN_RESUME_ATTRIBUTES

RESUME = b"""Taylor Morgan
taylor.morgan@example.test | (617) 555-0199
https://www.linkedin.com/in/taylor-morgan-demo
https://github.com/tmorgan-demo

SUMMARY
Backend engineer building reliable cloud services.

SKILLS
Python, FastAPI, AWS, PostgreSQL, Docker, Terraform

EXPERIENCE
Senior Engineer, Example Company
Built Python APIs and AWS platforms.

EDUCATION
BS Computer Science, Example University
"""


def test_deterministic_resume_parser_extracts_typed_proposals():
    text = extract_resume_text("resume.txt", "text/plain", RESUME)
    by_key = {fact["key"]: fact["value"] for fact in propose_resume_facts(text)}
    assert by_key["identity.full_name"] == "Taylor Morgan"
    assert by_key["contact.email"] == "taylor.morgan@example.test"
    assert by_key["links.github"] == "https://github.com/tmorgan-demo"
    assert "Python" in by_key["skills"]
    assert "Example University" in by_key["education.1"]


def test_skill_normalization_keeps_names_and_drops_provider_metadata():
    assert _normalize_skill_values([
        "Name: Generative AI, Category: Artificial Intelligence",
        "Category: Cloud",
        "Python | Source text: Python, Category: Language",
    ]) == ["Generative AI", "Python"]


def test_skill_normalization_repairs_saved_provider_object_strings():
    assert _normalize_skill_values([
        {"name": "Amazon Bedrock", "category": "Generative AI"},
        "{'name': 'FastAPI', 'category': 'Backend', 'source_text': 'FastAPI'}",
        '{"name":"Python","category":"Programming"}',
        "{'category': 'Cloud'}",
    ]) == ["Amazon Bedrock", "FastAPI", "Python"]


def test_golden_catalog_covers_common_ats_fields_and_marks_missing_values():
    assert len(GOLDEN_RESUME_ATTRIBUTES) >= 150
    keys = {item["key"] for item in GOLDEN_RESUME_ATTRIBUTES}
    assert {"experience[].company", "experience[].role", "experience[].start_month", "experience[].end_month", "experience[].responsibilities", "education[].institution", "education[].start_year", "certification[].name", "project[].technologies"} <= keys
    assert any(item["source_policy"] == "candidate_only" for item in GOLDEN_RESUME_ATTRIBUTES)


def test_resume_parser_accepts_html_json_and_rtf_text_exports():
    html = b"<html><body><h1>Riley Example</h1><p>riley@example.test</p><script>alert('ignore')</script></body></html>"
    html_text = extract_resume_text("resume.html", "text/html", html)
    assert "Riley Example" in html_text
    assert "alert" not in html_text

    json_text = extract_resume_text("resume.json", "application/json", b'{"name": "Riley Example", "skills": ["Python"]}')
    assert "Riley Example" in json_text
    assert "Python" in json_text

    rtf_text = extract_resume_text("resume.rtf", "application/rtf", br"{\\rtf1\\ansi Riley Example\\par riley@example.test}")
    assert "Riley Example" in rtf_text
    assert "riley@example.test" in rtf_text


def test_image_resume_requires_configured_ocr():
    with pytest.raises(ScannedDocumentError):
        extract_resume_text("resume.png", "image/png", b"not-image-content")


def test_resume_upload_creates_review_only_facts(client):
    response = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("resume.txt", RESUME, "text/plain")},
    )
    assert response.status_code == 201
    result = response.json()
    assert result["parser"]["llm_used"] is False
    assert result["profile"]["schema_version"] == "1.0"
    assert result["profile_status"] == "proposed"
    assert result["profile"]["fields"]["contact.email"] == "taylor.morgan@example.test"
    assert result["profile"]["catalog_size"] >= 150
    assert not any(fact["key"] == "resume.summary" or fact["key"] in {"experience.1", "education.1"} for fact in result["proposed_facts"])
    attributes = {item["field_key"]: item for item in result["profile"]["attributes"]}
    assert attributes["contact.email"]["status"] == "found"
    assert attributes["profile.sponsorship_required"]["status"] == "candidate_only"
    assert result["proposed_facts"]
    assert all(fact["status"] == "proposed" for fact in result["proposed_facts"])
    profile = client.get("/v1/profile", headers={"X-User-ID": "demo-user"}).json()
    github = [fact for fact in profile["facts"] if fact["key"] == "links.github"]
    assert github and github[-1]["status"] == "proposed"
    assert github[-1]["evidence"][0]["source_type"] == "document"
    assert profile["extracted_profile_version"] == 1
    assert profile["extracted_profile_status"] == "proposed"
    assert profile["extracted_profile"] == result["profile"]
    client.post("/v1/profile/facts:approve-all", headers={"X-User-ID": "demo-user"})
    content = client.get(f"/v1/documents/{result['id']}/content", headers={"X-User-ID": "demo-user"})
    assert content.status_code == 200
    assert content.content == RESUME


def test_candidate_can_select_a_resume_profile_version_for_autofill(client):
    first = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("backend-profile.txt", RESUME, "text/plain")},
    )
    assert first.status_code == 201
    client.post("/v1/profile/facts:approve-all", headers={"X-User-ID": "demo-user"})
    second_resume = RESUME.replace(b"taylor.morgan@example.test", b"taylor.ai@example.test")
    second = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("ai-profile.txt", second_resume, "text/plain")},
    )
    assert second.status_code == 201
    client.post("/v1/profile/facts:approve-all", headers={"X-User-ID": "demo-user"})

    versions = client.get("/v1/profile/versions", headers={"X-User-ID": "demo-user"})
    assert versions.status_code == 200
    assert [item["version"] for item in versions.json()] == [2, 1]
    assert versions.json()[0]["selected"] is True

    selected = client.post("/v1/profile/versions/1/select", headers={"X-User-ID": "demo-user"})
    assert selected.status_code == 200
    profile = client.get("/v1/profile", headers={"X-User-ID": "demo-user"}).json()
    assert profile["selected_profile"]["version"] == 1
    active_email = next(fact["value"] for fact in profile["facts"] if fact["key"] == "contact.email" and fact["status"] == "approved")
    assert active_email == "taylor.morgan@example.test"
    same = client.post("/v1/profile/versions/1/select", headers={"X-User-ID": "demo-user"})
    assert same.status_code == 200
    assert same.json()["no_change"] is True
    profile_after_same_selection = client.get("/v1/profile", headers={"X-User-ID": "demo-user"}).json()
    assert next(fact["value"] for fact in profile_after_same_selection["facts"] if fact["key"] == "contact.email" and fact["status"] == "approved") == "taylor.morgan@example.test"


def test_multiple_experiences_are_separate_facts():
    resume = b"""Alex Candidate
alex@example.test

EXPERIENCE
Senior Engineer | Alpha Corp
January 2022 - Present
Built cloud APIs.

Engineer | Beta Corp
June 2019 - December 2021
Built data services.

EDUCATION
BS Computer Science | Example University
"""
    text = extract_resume_text("resume.txt", "text/plain", resume)
    by_key = {fact["key"]: fact["value"] for fact in propose_resume_facts(text)}
    assert "Alpha Corp" in by_key["experience.1"]
    assert "Beta Corp" in by_key["experience.2"]


def test_structured_parser_keeps_attached_resume_roles_dates_clients_and_context():
    text = """SANDEEP KUMAR
Erie, PA | sandeep@example.test | (814) 218-7624 | linkedin.com/in/sandeep-kumar-genai

PROFESSIONAL EXPERIENCE
GENERATIVE AI ENGINEERING LEAD & ARCHITECT AUG 2023 - PRESENT
CGI Inc. / Fannie Mae | Erie, PA
� Lead GenAI engineering for document analysis and explainable decision support.
� Built Python microservices and AWS serverless components.
SENIOR AWS SOLUTIONS ARCHITECT / ENGINEERING LEAD NOV 2020 - AUG 2023
Tata Consultancy Services / Wabtec (GE Transportation) | Erie, PA
� Led AWS modernization and Java/Spring Boot services.
TECHNICAL ARCHITECT/FULL-STACK LEAD NOV 2016 - NOV 2020
Tata Consultancy Services / Wabtec (GE Transportation) | Erie, PA
� Owned API architecture and technical delivery.
TECHNICAL LEAD / FULL-STACK ENGINEER MAR 2012 - OCT 2016
Tata Consultancy Services | Noida, India
� Developed Java enterprise applications.

CERTIFICATIONS & EDUCATION
AWS Certified Generative AI Developer - Professional
AWS SysOps Administrator
EDUCATION
Bachelor of Technology
Computer Science & Engineering
Shri Mata Vaishno Devi University (SMVDU)
2007 - 2011
"""
    profile = structured_resume_profile(text)
    assert len(profile.experiences) == 4
    assert [(item.title, item.start_date, item.end_date) for item in profile.experiences] == [
        ("GENERATIVE AI ENGINEERING LEAD & ARCHITECT", "AUG 2023", "PRESENT"),
        ("SENIOR AWS SOLUTIONS ARCHITECT / ENGINEERING LEAD", "NOV 2020", "AUG 2023"),
        ("TECHNICAL ARCHITECT/FULL-STACK LEAD", "NOV 2016", "NOV 2020"),
        ("TECHNICAL LEAD / FULL-STACK ENGINEER", "MAR 2012", "OCT 2016"),
    ]
    assert profile.experiences[0].employer == "CGI Inc."
    assert profile.experiences[0].company == "CGI Inc."
    assert profile.experiences[0].client == "Fannie Mae"
    assert profile.experiences[0].start_date_normalized == "2023-08"
    assert profile.experiences[0].start_month == "August"
    assert profile.experiences[0].start_year == "2023"
    assert profile.experiences[0].end_date == "PRESENT"
    assert profile.experiences[0].end_month is None
    assert profile.experiences[0].end_year is None
    assert len(profile.experiences[0].bullets) == 2
    assert profile.education[0].institution == "Shri Mata Vaishno Devi University (SMVDU)"
    assert profile.education[0].field_of_study == "Computer Science & Engineering"
    assert profile.education[0].start_year == "2007"
    assert profile.education[0].end_year == "2011"
    assert "AWS SysOps Administrator" in profile.certifications


def test_column_resume_separates_project_context_from_company_and_responsibilities():
    profile = structured_resume_profile("""SANDEEP KUMAR
CERTIFICATIONS
AWS Certified Generative AI
Developer- Professional
AWS Certified AI Practitioner
PROFESSIONAL EXPERIENCE
GENERATIVE AI TECHNICAL LEAD
FANNIE MAE (CGI INC.) ERIE, UNITED STATES / AUG 2023 - PRESENT
Project Description: MF Red Flag Service (MFRFS) - AI-Powered Document
Intelligence & Risk Analysis Platform- Served as Technical Lead for an AI-powered
underwriting intelligence platform.
Accomplishments
- Served as Technical Lead for a production-grade enterprise AI platform.
Cloud & AWS Services
Amazon Bedrock, Lambda, S3
policy compliance through explainable insights.
- Designed an explainable RAG workflow.
PREVIOUS WORK EXPERIENCES
JAVA DEVELOPER | Tata Consultancy Services
NOIDA, INDIA / MARCH 2014 - OCT 2016
- Developed Java services.
SUPPORT ENGINEER | Tata Consultancy Services
NOIDA, INDIA / MAR 2012 - FEB 2014
- Supported enterprise applications.
""")
    assert len(profile.experiences) == 3
    first = profile.experiences[0]
    assert first.employer == "CGI INC."
    assert first.client == "FANNIE MAE"
    assert first.location == "ERIE, UNITED STATES"
    assert first.project_name.startswith("MF Red Flag Service (MFRFS)")
    assert first.description.startswith("Served as Technical Lead for an AI-powered underwriting intelligence platform")
    assert first.bullets[0].startswith("Served as Technical Lead for a production-grade")
    assert not any("Cloud & AWS Services" in item for item in first.bullets)
    assert profile.certifications == ["AWS Certified Generative AI Developer- Professional", "AWS Certified AI Practitioner"]


def test_pdf_page_banner_does_not_become_next_role_company_or_responsibility():
    profile = structured_resume_profile("""SANDEEP KUMAR | GENERATIVE AI ENGINEERING LEAD & ARCHITECT | PAGE 1
PROFESSIONAL EXPERIENCE
GENERATIVE AI ENGINEERING LEAD & ARCHITECT AUG 2023 - PRESENT
CGI Inc. / Fannie Mae | Erie, PA
- Led GenAI engineering for the underwriting platform.
SANDEEP KUMAR | GENERATIVE AI ENGINEERING LEAD & ARCHITECT | PAGE 2
SENIOR AWS SOLUTIONS ARCHITECT / ENGINEERING LEAD NOV 2020 - AUG 2023
Tata Consultancy Services / Wabtec (GE Transportation) | Erie, PA
- Led AWS modernization and hands-on engineering.
TECHNICAL ARCHITECT/FULL-STACK LEAD NOV 2016 - NOV 2020
Tata Consultancy Services / Wabtec (GE Transportation) | Erie, PA
- Owned API architecture and technical delivery.
TECHNICAL LEAD / FULL-STACK ENGINEER MAR 2012 - OCT 2016
Tata Consultancy Services | Noida, India
- Developed Java enterprise applications.
""")
    assert [(item.employer, item.client, item.location) for item in profile.experiences] == [
        ("CGI Inc.", "Fannie Mae", "Erie, PA"),
        ("Tata Consultancy Services", "Wabtec (GE Transportation)", "Erie, PA"),
        ("Tata Consultancy Services", "Wabtec (GE Transportation)", "Erie, PA"),
        ("Tata Consultancy Services", None, "Noida, India"),
    ]
    assert not any("PAGE 2" in str(item.employer) or item.location == "PAGE 2" for item in profile.experiences)
    assert not any("Tata Consultancy Services / Wabtec" in bullet for item in profile.experiences for bullet in item.bullets)


def test_docx_column_order_rejoins_bullets_with_their_role_headers():
    profile = structured_resume_profile("""Full Stack Software Engineering Lead with 14+ years of experience designing enterprise platforms.

� Led GenAI engineering for underwriting intelligence.
� Built Python and AWS document-processing services.

� Architected AWS modernization programs with Python and Java.
� Reduced hosting costs through migration.

� Owned Java/Spring Boot API architecture and delivery.
� Led an onsite-offshore engineering team.

� Developed Java enterprise applications and REST integrations.
� Improved synchronization performance by 600%.

SANDEEP KUMAR
PROFESSIONAL EXPERIENCE
FULL STACK AI LEAD/AI ARCHITECT | AUG 2023 - PRESENT
CGI Inc. / Fannie Mae | Erie, PA |
SENIOR FULL STACK ENGINEERING LEAD/AWS ARCHITECT | NOV 2020 - AUG 2023
Tata Consultancy Services / Wabtec (GE Transportation) | Erie, PA |
TECHNICAL ARCHITECT | NOV 2016 - NOV 2020
Tata Consultancy Services / Wabtec (GE Transportation) | Erie, PA |
TECHNICAL LEAD / FULL STACK ENGINEER | MAR 2012 - OCT 2016
Tata Consultancy Services | Noida, India |
""")
    assert profile.full_name == "SANDEEP KUMAR"
    assert [item.employer for item in profile.experiences] == [
        "CGI Inc.", "Tata Consultancy Services", "Tata Consultancy Services", "Tata Consultancy Services",
    ]
    assert [item.location for item in profile.experiences] == ["Erie, PA", "Erie, PA", "Erie, PA", "Noida, India"]
    assert [len(item.bullets) for item in profile.experiences] == [2, 2, 2, 2]
    assert profile.experiences[1].bullets[0].startswith("Architected AWS modernization")


def test_docx_style_resume_with_inline_headers_keeps_company_education_and_certifications_separate():
    text = """SANDEEP KUMAR
1433 Bear Creek Ln, Erie, PA 16509 | sandeep@example.test
CERTIFICATIONS
AWS Certified Generative AI Developer - Professional | AWS Solutions Architect | AWS Certified AI Practitioner | AWS Developer Associate | AWS SysOps Administrator
PROFESSIONAL EXPERIENCE
Generative AI Solutions Architect | CGI INC. / Fannie Mae | Erie, PA | Aug 2023 - Present
Serve as GenAI solution lead for an underwriting intelligence platform.
Architected a production Amazon Bedrock platform with agentic workflows.
Senior AWS Solutions Architect | Tata Consultancy Services / Wabtec | Erie, PA | Nov 2020 - Aug 2023
Owned AWS solution architecture for cloud modernization initiatives.
Technical Architect | Tata Consultancy Services / Wabtec | Erie, PA | Nov 2016 - Nov 2020
Led architecture workshops and solution design sessions.
Technical Lead / Software Engineer | Tata Consultancy Services | Noida, India | Mar 2012 - Oct 2016
Built reusable service frameworks and integration automation.
EDUCATION
Bachelor of Engineering, Computer Science and Engineering | Shri Mata Vaishno Devi University | May 2007 - Apr 2011
"""
    profile = structured_resume_profile(text)
    assert [(item.title, item.employer, item.client) for item in profile.experiences] == [
        ("Generative AI Solutions Architect", "CGI INC.", "Fannie Mae"),
        ("Senior AWS Solutions Architect", "Tata Consultancy Services", "Wabtec"),
        ("Technical Architect", "Tata Consultancy Services", "Wabtec"),
        ("Technical Lead / Software Engineer", "Tata Consultancy Services", None),
    ]
    assert profile.experiences[0].bullets[0].startswith("Serve as GenAI solution lead")
    assert profile.education[0].institution == "Shri Mata Vaishno Devi University"
    assert profile.education[0].degree == "Bachelor of Engineering"
    assert profile.education[0].field_of_study == "Computer Science and Engineering"
    assert [item.name for item in profile.certification_records] == profile.certifications


@pytest.mark.anyio
async def test_resume_validation_repairs_project_company_and_role_mapping():
    text = """ALEX CANDIDATE
PROFESSIONAL EXPERIENCE
Generative AI Engineering Lead | CGI Inc. / Fannie Mae | Erie, PA | Aug 2023 - Present
Serve as GenAI lead for the MF Red Flag Service underwriting platform.
"""
    model_profile = ResumeProfile(
        full_name="Alex Candidate",
        experiences=[
            ExperienceRecord(
                employer="Project: MF Red Flag Service - enterprise GenAI underwriting intelligence platform",
                company="Project: MF Red Flag Service - enterprise GenAI underwriting intelligence platform",
                title="FANNIE MAE (CGI INC.)",
                start_date="Aug 2023",
                end_date="Present",
                current=True,
                bullets=["Serve as GenAI lead for the MF Red Flag Service underwriting platform."],
            )
        ],
    )
    repaired, report, agents = await validate_and_repair_resume(model_profile, text, None)
    experience = repaired.experiences[0]
    assert experience.employer == "CGI Inc."
    assert experience.client == "Fannie Mae"
    assert experience.title == "Generative AI Engineering Lead"
    assert experience.start_date == "Aug 2023"
    assert report.status == "repaired"
    assert "experience.1.employer" in report.repairs
    assert agents == ["resume_profile_critic"]


@pytest.mark.anyio
async def test_resume_validation_deduplicates_alias_responsibility_lists():
    text = """ALEX CANDIDATE
PROFESSIONAL EXPERIENCE
Engineer | Example Corp | Boston, MA | Jan 2020 - Dec 2021
Built reliable APIs.
"""
    model_profile = ResumeProfile(
        full_name="Alex Candidate",
        experiences=[
            ExperienceRecord(
                employer="Example Corp",
                title="Engineer",
                start_date="Jan 2020",
                end_date="Dec 2021",
                bullets=["Built reliable APIs.", "Built reliable APIs."],
                responsibilities=["Built reliable APIs."],
            )
        ],
    )
    repaired, report, _ = await validate_and_repair_resume(model_profile, text, None)
    assert repaired.experiences[0].bullets == ["Built reliable APIs."]
    assert repaired.experiences[0].responsibilities == ["Built reliable APIs."]
    assert report.status == "repaired"


@pytest.mark.anyio
async def test_resume_validation_uses_bounded_model_repair_when_boundaries_are_unavailable():
    text = "Alex Candidate\nPROFESSIONAL SUMMARY\nCloud engineer."
    original = ResumeProfile(
        full_name="Alex Candidate",
        experiences=[ExperienceRecord(employer="Project: wrong", title="FANNIE MAE (CGI INC.)")],
    )

    class RepairGateway:
        enabled = True

        async def repair_resume_profile(self, _text, _profile, _issues):
            return ResumeProfile(
                full_name="Alex Candidate",
                experiences=[ExperienceRecord(employer="CGI Inc.", title="Engineering Lead")],
            )

    repaired, report, agents = await validate_and_repair_resume(original, text, RepairGateway())
    assert repaired.experiences[0].employer == "CGI Inc."
    assert report.model_repair_used is True
    assert report.iterations == 2
    assert agents == ["resume_profile_critic", "resume_profile_repair"]


def test_resume_subsections_do_not_leak_into_the_last_experience():
    text = """PROFESSIONAL SUMMARY
GenAI architect with enterprise delivery experience.
CORE AI ARCHITECTURE SKILLS
RAG, Bedrock, agentic AI, governance.
PROFESSIONAL EXPERIENCE
Architect | Example Corp | Boston, MA | Jan 2020 - Present
Built reliable cloud platforms.
SELECTED GENAI ARCHITECTURE OUTCOMES
Reduced review time from 15 days to 3 days.
AWARDS AND RECOGNITION
Star Performer Award.
EDUCATION
Bachelor of Engineering | Example University | 2015 - 2019
"""
    profile = structured_resume_profile(text)
    assert profile.experiences[0].description == "Built reliable cloud platforms."
    assert "CORE AI ARCHITECTURE SKILLS" not in (profile.professional_summary or "")
    assert profile.additional_sections["Selected Genai Architecture Outcomes"] == ["Reduced review time from 15 days to 3 days."]
    assert profile.additional_sections["Awards"] == ["Star Performer Award."]


@pytest.mark.anyio
async def test_model_profile_is_repaired_by_structural_boundaries():
    text = """Alex Candidate
PROFESSIONAL EXPERIENCE
Lead Engineer JAN 2023 - PRESENT
Alpha / Client A | Boston, MA
� Built platform APIs.
Engineer JAN 2020 - DEC 2022
Beta | Boston, MA
� Built data services.
"""

    class FakeGateway:
        enabled = True
        model = "test-model"

        async def parse_resume(self, _resume_text):
            return ResumeProfile(
                full_name="Alex Candidate",
                experiences=[ExperienceRecord(employer="Wrong merge", title="Lead Engineer", start_date="2023", current=True)],
            )

    result = await CandidateProfileIntakeAgent(FakeGateway()).run(text)
    assert result.profile["experiences"][0]["employer"] == "Alpha"
    assert result.profile["experiences"][0]["client"] == "Client A"
    assert len(result.profile["experiences"]) == 2
    assert result.agent_steps == ["resume_attribute_catalog", "resume_extraction", "resume_profile_validation"]


def test_ai_profile_preserves_additional_resume_sections_as_proposed_facts():
    profile = ResumeProfile.model_validate({"additional_sections": {"Volunteering": ["Food bank coordinator"], "Languages": ["English", "French"]}})
    proposals = proposals_from_ai_profile(profile)
    by_key = {fact["key"]: fact["value"] for fact in proposals}
    assert by_key["profile.additional.volunteering"] == '["Food bank coordinator"]'
    assert by_key["profile.additional.languages"] == '["English", "French"]'


def test_ai_profile_proposals_use_one_canonical_field_per_record():
    profile = ResumeProfile.model_validate({
        "experiences": [{
            "employer": "Example Systems",
            "company": "Example Systems",
            "organization": "Example Systems",
            "title": "Platform Engineer",
            "start_date": "JAN 2020",
            "start_month": "January",
            "start_year": "2020",
            "end_date": "DEC 2022",
            "end_month": "December",
            "end_year": "2022",
            "description": "Built reliable APIs.",
            "bullets": ["Built reliable APIs."],
        }],
        "education": [{
            "institution": "Example University",
            "degree": "B.S.",
            "field_of_study": "Computer Science",
            "major": "Computer Science",
            "start_date": "2016",
            "start_year": "2016",
            "end_date": "2020",
            "end_year": "2020",
        }],
    })
    proposals = proposals_from_ai_profile(profile)
    by_key = {fact["key"]: fact for fact in proposals}
    assert by_key["experience.1.employer"]["label"] == "Experience 1 - Company"
    assert by_key["experience.1.title"]["label"] == "Experience 1 - Role"
    assert by_key["experience.1.description"]["label"] == "Experience 1 - Responsibilities"
    assert by_key["education.1.field"]["label"] == "Education 1 - Field of study"
    assert not {"experience.1.company", "experience.1.role", "experience.1.start_year", "experience.1.end_year", "education.1.field_of_study", "education.1.start_year", "education.1.end_year"} & by_key.keys()


def test_scanned_pdf_upload_uses_ocr_before_candidate_profile_extraction(client, monkeypatch):
    pdf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    writer.write(pdf)
    data = pdf.getvalue()

    with pytest.raises(ScannedPDFError):
        extract_resume_text("scan.pdf", "application/pdf", data)

    async def fake_ocr_document(document_bytes, media_type):
        assert document_bytes == data
        assert media_type == "application/pdf"
        return RESUME.decode("utf-8")

    async def fake_parse_resume(_):
        raise GatewayError("test fallback")

    monkeypatch.setattr(profile_intake_agent.model_gateway, "api_key", "test-key")
    monkeypatch.setattr(profile_intake_agent.model_gateway, "ocr_document", fake_ocr_document)
    monkeypatch.setattr(profile_intake_agent.model_gateway, "parse_resume", fake_parse_resume)
    response = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("scan.pdf", data, "application/pdf")},
    )

    assert response.status_code == 201
    assert response.json()["ocr_used"] is True
    assert any(fact["key"] == "contact.email" for fact in response.json()["proposed_facts"])


def test_scanned_pdf_without_ocr_provider_returns_actionable_error(client):
    pdf = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    writer.write(pdf)
    response = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("scan.pdf", pdf.getvalue(), "application/pdf")},
    )

    assert response.status_code == 422
    assert "requires OCR" in response.json()["error"]["message"]


def test_identical_resume_upload_reuses_profile_version_and_review_state(client):
    first = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("resume.txt", RESUME, "text/plain")},
    )
    assert first.status_code == 201
    second = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("resume-copy.txt", RESUME, "text/plain")},
    )
    assert second.status_code == 201
    result = second.json()
    assert result["no_change"] is True
    assert result["id"] == first.json()["id"]
    assert result["profile_version"] == first.json()["profile_version"] == 1
    assert client.get("/v1/documents", headers={"X-User-ID": "demo-user"}).json().__len__() == 1
    client.post("/v1/profile/facts:approve-all", headers={"X-User-ID": "demo-user"})
    approved_repeat = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("resume-approved-copy.txt", RESUME, "text/plain")},
    ).json()
    assert approved_repeat["no_change"] is True
    assert approved_repeat["profile_status"] == "approved"


def test_identical_resume_is_reprocessed_after_parser_upgrade(client, monkeypatch):
    first = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("resume.txt", RESUME, "text/plain")},
    )
    assert first.status_code == 201

    import apps.api.nextrole.main as main_module
    import packages.agents.profile_intake as intake_module

    monkeypatch.setattr(main_module, "RESUME_PIPELINE_VERSION", "test-upgraded-pipeline")
    monkeypatch.setattr(intake_module, "RESUME_PIPELINE_VERSION", "test-upgraded-pipeline")
    second = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("resume-copy.txt", RESUME, "text/plain")},
    )
    assert second.status_code == 201
    assert second.json()["no_change"] is False
    assert second.json()["id"] != first.json()["id"]
    assert second.json()["profile_version"] == 2


def test_extract_resume_text_removes_replacement_glyphs_before_structuring():
    text = extract_resume_text("resume.txt", "text/plain", b"Jane Candidate\nSenior Engineer | Example Co\nJune\xef\xbf\xbd23 - Present\n")
    assert "�" not in text
    assert "June 23" in text


def test_structured_experience_normalizes_two_digit_apostrophe_dates():
    profile = structured_resume_profile("""Jane Candidate
PROFESSIONAL EXPERIENCE
Example Co | Senior Engineer
June’23-Present
- Built reliable APIs.
""")
    assert profile.experiences[0].start_date == "June 2023"
    assert profile.experiences[0].start_month == "June"
    assert profile.experiences[0].start_year == "2023"


def test_structured_experience_recovers_a_resume_without_an_experience_heading():
    profile = structured_resume_profile("""Yashasvi Candidate
Skills
Python, AWS, LangChain
Software Engineer May 2024-Present
The University of Texas at Arlington, USA
Developed a conversational AI agent.
Software Engineering Associate Nov 2021-Jun 2022
ANT Creatives, India
Spearheaded REST APIs.
Projects
Built a data service.
Education
Master of Science, 2024
""")
    assert [item.title for item in profile.experiences] == ["Software Engineer", "Software Engineering Associate"]
    assert profile.experiences[0].employer == "The University of Texas at Arlington, USA"


def test_inline_section_heading_and_compact_education_header_are_split():
    profile = structured_resume_profile("""Sravya Maddi | sravya@example.test
Objective: Full-stack Java developer with eight years of experience.
Professional Experience: Tipalti, TX Full Stack Java Developer Jan 23 - Present
Built secure services.
Education : Information Technology (B. TECH) NRI Institute of Technology Sep 11 - Apr 15
""")
    assert len(profile.experiences) == 1
    assert profile.experiences[0].employer == "Tipalti"
    assert profile.education[0].institution == "NRI Institute of Technology"
    assert profile.education[0].degree == "B. TECH"
    assert profile.education[0].field_of_study == "Information Technology"
    assert profile.education[0].start_year == "2011"
    assert profile.education[0].end_year == "2015"

    company_first = structured_resume_profile("""Candidate
Experience
Northstar Labs | Senior Backend Engineer | Jan 2022 - Present
Built reliable APIs.
""")
    assert company_first.experiences[0].employer == "Northstar Labs"
    assert company_first.experiences[0].title == "Senior Backend Engineer"


def test_docx_compact_education_preserves_field_and_closing_parenthesis():
    profile = structured_resume_profile("""Sandeep Kumar
CERTIFICATIONS & EDUCATION
AWS Certifications: AWS Certified Generative AI Developer - Professional (AIP-C01) | AWS Certified Solutions Architect - Associate | AWS Certified AI Practitioner | AWS Certified Developer - Associate | AWS SysOps Administrator
Education: Bachelor of Technology, Computer Science & Engineering - Shri Mata Vaishno Devi University (SMVDU), 2007-2011
""")
    assert len(profile.education) == 1
    education = profile.education[0]
    assert education.institution == "Shri Mata Vaishno Devi University (SMVDU)"
    assert education.field_of_study == "Computer Science & Engineering"
    assert education.degree == "Bachelor of Technology"
    assert education.start_year == "2007"
    assert education.end_year == "2011"
    assert [item.name for item in profile.certification_records] == [
        "AWS Certified Generative AI Developer - Professional",
        "AWS Certified Solutions Architect - Associate",
        "AWS Certified AI Practitioner",
        "AWS Certified Developer - Associate",
        "AWS SysOps Administrator",
    ]
    assert all(item.issuer == "AWS" for item in profile.certification_records)
    assert profile.certification_records[0].credential_id == "AIP-C01"
