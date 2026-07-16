from apps.api.nextrole.resume_parser import extract_resume_text, propose_resume_facts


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


def test_resume_upload_creates_review_only_facts(client):
    response = client.post(
        "/v1/documents/upload-file",
        headers={"X-User-ID": "demo-user"},
        files={"file": ("resume.txt", RESUME, "text/plain")},
    )
    assert response.status_code == 201
    result = response.json()
    assert result["parser"]["llm_used"] is False
    assert result["proposed_facts"]
    assert all(fact["status"] == "proposed" for fact in result["proposed_facts"])
    profile = client.get("/v1/profile", headers={"X-User-ID": "demo-user"}).json()
    github = [fact for fact in profile["facts"] if fact["key"] == "links.github"]
    assert github and github[-1]["status"] == "proposed"
    assert github[-1]["evidence"][0]["source_type"] == "document"
    client.post("/v1/profile/facts:approve-all", headers={"X-User-ID": "demo-user"})
    content = client.get(f"/v1/documents/{result['id']}/content", headers={"X-User-ID": "demo-user"})
    assert content.status_code == 200
    assert content.content == RESUME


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
