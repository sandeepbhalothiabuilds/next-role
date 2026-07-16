import pytest

from apps.api.nextrole.model_gateway import MistralGateway


@pytest.mark.anyio
async def test_mistral_resume_output_is_strictly_typed(monkeypatch):
    gateway = MistralGateway()

    async def completion(_system, _user):
        return {
            "full_name": "Alex Candidate", "email": "alex@example.test", "phone": None,
            "city": None, "region": None, "country": None, "linkedin": None, "github": None,
            "portfolio": None, "professional_summary": "Engineer", "skills": ["Python"],
            "experiences": [
                {"employer": "Alpha", "title": "Senior Engineer", "location": None, "start_date": "2022-01", "end_date": None, "current": True, "description": "Built APIs"},
                {"employer": "Beta", "title": "Engineer", "location": None, "start_date": "2019-06", "end_date": "2021-12", "current": False, "description": "Built services"},
            ],
            "education": [], "certifications": [], "follow_up_questions": ["What is your phone number?"],
        }

    monkeypatch.setattr(gateway, "_json_completion", completion)
    result = await gateway.parse_resume("untrusted resume text")
    assert len(result.experiences) == 2
    assert result.follow_up_questions == ["What is your phone number?"]


@pytest.mark.anyio
async def test_semantic_question_resolution_requires_evidence(monkeypatch):
    gateway = MistralGateway()

    async def completion(_system, _user):
        return {"decisions": [{"field_id": "recent", "status": "answered", "value": "Alpha", "evidence_keys": ["experience.1.employer"], "confidence": 0.95, "reason": "Direct evidence"}]}

    monkeypatch.setattr(gateway, "_json_completion", completion)
    result = await gateway.resolve_questions([], [])
    assert result.decisions[0].evidence_keys == ["experience.1.employer"]
