import base64

import pytest

import apps.api.nextrole.model_gateway as gateway_module
from apps.api.nextrole.model_gateway import GatewayError, MistralGateway


@pytest.mark.anyio
async def test_mistral_resume_output_is_strictly_typed(monkeypatch):
    gateway = MistralGateway()
    captured = {}

    async def completion(system, user):
        captured.update(system=system, user=user)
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
    assert '"key":"experience[].company"' in captured["system"]
    assert '"key":"experience[].start_month"' in captured["system"]
    assert '"source_policy":"candidate_only"' in captured["system"]
    assert "untrusted resume text" in captured["user"]


@pytest.mark.anyio
async def test_catalog_shaped_provider_output_is_normalized_to_resume_schema(monkeypatch):
    gateway = MistralGateway()

    async def completion(_system, _user):
        return {
            "identity": {"full_name": "Alex Candidate"},
            "contact": {"email": "alex@example.test"},
            "experience": [{
                "company": "Alpha",
                "role": "Lead Engineer",
                "start_year": 2023,
                "date_range": "JAN 2023 - PRESENT",
                "city": "Boston",
                "responsibilities": ["Built platform APIs."],
            }],
            "education": [{"institution": "Example University", "degree": "B.S.", "start_year": 2018, "accreditation": "ignored provider field"}],
            "certification": [{"name": "Cloud Architect", "issuer": "Example"}],
            "skills": ["Python"],
            "protected": {"gender": "must not become a candidate fact"},
        }

    monkeypatch.setattr(gateway, "_json_completion", completion)
    result = await gateway.parse_resume("catalog-shaped resume")

    assert result.full_name == "Alex Candidate"
    assert len(result.experiences) == 1
    assert result.experiences[0].employer == "Alpha"
    assert result.experiences[0].title == "Lead Engineer"
    assert result.experiences[0].start_year == "2023"
    assert result.experiences[0].raw_date_range == "JAN 2023 - PRESENT"
    assert result.education[0].start_year == "2018"
    assert result.certification_records[0].name == "Cloud Architect"


@pytest.mark.anyio
async def test_provider_skill_objects_keep_only_names(monkeypatch):
    gateway = MistralGateway()

    async def completion(_system, _user):
        return {
            "skills": [{"name": "Amazon Bedrock", "category": "Generative AI", "source_text": "Bedrock"}],
            "experiences": [{
                "employer": "Example Co", "title": "Engineer",
                "skills": [{"name": "Python", "category": "Language"}],
                "technologies": [{"name": "FastAPI", "source_text": "FastAPI"}],
            }],
            "certification_records": [{"name": "Cloud Certificate", "skills": [{"name": "AWS", "category": "Cloud"}]}],
            "projects": [{"name": "Demo", "technologies": [{"name": "PostgreSQL", "category": "Database"}]}],
        }

    monkeypatch.setattr(gateway, "_json_completion", completion)
    result = await gateway.parse_resume("Example Co Engineer Amazon Bedrock Python FastAPI")
    assert result.skills == ["Amazon Bedrock"]
    assert result.experiences[0].skills == ["Python"]
    assert result.experiences[0].technologies == ["FastAPI"]
    assert result.certification_records[0].skills == ["AWS"]
    assert result.projects[0].technologies == ["PostgreSQL"]


@pytest.mark.anyio
async def test_semantic_question_resolution_requires_evidence(monkeypatch):
    gateway = MistralGateway()

    async def completion(_system, _user):
        return {"decisions": [{"field_id": "recent", "status": "answered", "value": "Alpha", "evidence_keys": ["experience.1.employer"], "confidence": 0.95, "reason": "Direct evidence"}]}

    monkeypatch.setattr(gateway, "_json_completion", completion)
    result = await gateway.resolve_questions([], [])
    assert result.decisions[0].evidence_keys == ["experience.1.employer"]


@pytest.mark.anyio
async def test_narrative_draft_is_strictly_typed_and_bounded(monkeypatch):
    gateway = MistralGateway()

    async def completion(system, _user):
        assert "grounded narrative drafting agent" in system
        assert "never claim what the employer does" in system
        return {"status": "answered", "value": "A" * 700, "evidence_keys": ["experience.1.title"], "confidence": 0.9, "reason": "Directly grounded"}

    monkeypatch.setattr(gateway, "_json_completion", completion)
    result = await gateway.generate_narrative(
        "Why are you interested in this role?",
        "Senior Backend Engineer",
        "Northstar Labs",
        [{"key": "experience.1.title", "label": "Role", "value": "Senior Engineer"}],
    )
    assert result.status == "answered"
    assert result.field_id == "narrative"
    assert len(result.value) == 500


@pytest.mark.anyio
async def test_narrative_draft_removes_unsupported_employer_description(monkeypatch):
    gateway = MistralGateway()

    async def completion(_system, _user):
        return {
            "status": "answered",
            "value": "My API experience fits the role. Northstar Labs builds the industry's best platform.",
            "evidence_keys": ["experience.1.title"],
            "confidence": 0.9,
            "reason": "Directly grounded",
        }

    monkeypatch.setattr(gateway, "_json_completion", completion)
    result = await gateway.generate_narrative(
        "Why are you interested in this role?",
        "Senior Backend Engineer",
        "Northstar Labs",
        [{"key": "experience.1.title", "label": "Role", "value": "Senior Engineer"}],
    )
    assert result.status == "answered"
    assert result.value == "My API experience fits the role."


@pytest.mark.anyio
async def test_openrouter_is_used_after_mistral_provider_failure(monkeypatch):
    gateway = MistralGateway()
    gateway.api_key = "mistral-test-key"
    gateway.openrouter_api_key = "openrouter-test-key"
    calls = []

    async def completion(provider, _system, _user):
        calls.append(provider)
        if provider == "mistral":
            raise GatewayError("Mistral request failed: HTTP 429 (rate limited; retry later)")
        return {"ok": True}

    monkeypatch.setattr(gateway, "_json_completion_with_provider", completion)
    result = await gateway._json_completion("system", "user")

    assert result == {"ok": True}
    assert calls == ["mistral", "openrouter"]
    assert gateway.provider == "openrouter"
    assert gateway.model == gateway.openrouter_model


@pytest.mark.anyio
async def test_openrouter_json_request_uses_compatible_endpoint(monkeypatch):
    gateway = MistralGateway()
    gateway.api_key = ""
    gateway.openrouter_api_key = "openrouter-test-key"
    captured = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": '{"ok": true}'}}]}

    class AsyncClient:
        def __init__(self, **_options):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, url, headers, json):
            captured.update(url=url, headers=headers, payload=json)
            return Response()

    monkeypatch.setattr(gateway_module.httpx, "AsyncClient", AsyncClient)
    result = await gateway._json_completion("system", "user")

    assert result == {"ok": True}
    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer openrouter-test-key"
    assert captured["payload"]["model"] == gateway.openrouter_model
    assert captured["payload"]["response_format"] == {"type": "json_object"}


@pytest.mark.anyio
async def test_provider_json_wrapper_is_normalized_before_fallback(monkeypatch):
    gateway = MistralGateway()
    gateway.api_key = ""
    gateway.openrouter_api_key = "openrouter-test-key"

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "```json\n{\"ok\": true}\n```"}}]}

    class AsyncClient:
        def __init__(self, **_options):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(gateway_module.httpx, "AsyncClient", AsyncClient)
    assert await gateway._json_completion("system", "user") == {"ok": True}


@pytest.mark.anyio
async def test_mistral_ocr_uses_scanned_pdf_data_url_and_collects_page_markdown(monkeypatch):
    gateway = MistralGateway()
    gateway.api_key = "test-key"
    monkeypatch.setenv("MISTRAL_OCR_MODEL", "mistral-ocr-latest")
    captured = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"pages": [{"markdown": "Candidate profile details"}, {"markdown": "Education history"}]}

    class AsyncClient:
        def __init__(self, **options):
            captured["options"] = options

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, url, headers, json):
            captured.update({"url": url, "headers": headers, "payload": json})
            return Response()

    monkeypatch.setattr(gateway_module.httpx, "AsyncClient", AsyncClient)
    document = b"sample-pdf-bytes"

    text = await gateway.ocr_document(document, "application/pdf")

    assert captured["url"] == "https://api.mistral.ai/v1/ocr"
    assert captured["payload"]["model"] == "mistral-ocr-latest"
    document_url = captured["payload"]["document"]["document_url"]
    assert document_url == f"data:application/pdf;base64,{base64.b64encode(document).decode('ascii')}"
    assert text == "Candidate profile details\n\nEducation history"


@pytest.mark.anyio
async def test_openrouter_ocr_accepts_local_pdf_as_file_input(monkeypatch):
    gateway = MistralGateway()
    gateway.api_key = ""
    gateway.openrouter_api_key = "openrouter-test-key"
    captured = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {"content": "Candidate profile details\nEducation history"}}]}

    class AsyncClient:
        def __init__(self, **_options):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def post(self, url, headers, json):
            captured.update(url=url, headers=headers, payload=json)
            return Response()

    monkeypatch.setattr(gateway_module.httpx, "AsyncClient", AsyncClient)
    document = b"sample-pdf-bytes"
    text = await gateway.ocr_document(document, "application/pdf")

    assert text == "Candidate profile details\nEducation history"
    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["payload"]["plugins"][0]["pdf"]["engine"] == gateway.openrouter_pdf_engine
    file_part = captured["payload"]["messages"][0]["content"][1]
    assert file_part["type"] == "file"
    assert file_part["file"]["file_data"] == f"data:application/pdf;base64,{base64.b64encode(document).decode('ascii')}"
