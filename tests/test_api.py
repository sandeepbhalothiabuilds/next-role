from datetime import datetime, timedelta

import pytest

ORIGIN = "http://example.test"


def headers(key=None, user="demo-user"):
    result = {"X-User-ID": user}
    if key:
        result["Idempotency-Key"] = key
    return result


def field(field_id, name, control="text", options=None, required=True):
    return {
        "field_id": field_id,
        "control": control,
        "accessible_name": name,
        "section_path": ["Application"],
        "required": required,
        "options": options or [],
        "validation": {},
        "target": {"role": control, "accessible_name": name, "stable_id": field_id, "field_name": field_id, "section_path": ["Application"]},
        "frame_origin": ORIGIN,
        "frame_supported": True,
    }


def resolve_body(fields, fingerprint="page-abc123"):
    return {
        "page": {"origin": ORIGIN, "url": ORIGIN + "/apply", "title": "Apply", "page_fingerprint": fingerprint, "scan_nonce": "nonce-12345678"},
        "fields": fields,
    }


def session(client, key="session-key-0001", user="demo-user"):
    response = client.post("/v1/application-sessions", headers=headers(key, user), json={"origin": ORIGIN, "job_title": "Engineer", "employer": "Example"})
    assert response.status_code == 201
    return response.json()["id"]


def test_health_and_profile_seed(client):
    assert client.get("/v1/health/live").json()["status"] == "ok"
    response = client.get("/v1/profile", headers=headers())
    assert response.status_code == 200
    assert response.headers["etag"] == 'W/"1"'
    assert any(f["key"] == "contact.email" and f["status"] == "approved" for f in response.json()["facts"])


def test_extension_preflight_allows_bearer_sessions(client):
    response = client.options(
        "/v1/me",
        headers={
            "Origin": "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,x-user-id",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    assert "authorization" in response.headers["access-control-allow-headers"].lower()


def test_local_registration_and_onboarding_status(client):
    registered = client.post("/v1/auth/register", json={"display_name": "Taylor Candidate"})
    assert registered.status_code == 201
    user = registered.json()["id"]
    status = client.get("/v1/onboarding/status", headers={"X-User-ID": user})
    assert status.status_code == 200
    assert status.json()["registered"] is True
    assert status.json()["next"] == "upload_profile"


def test_local_workspaces_can_be_listed_for_switching(client):
    registered = client.post("/v1/auth/register", json={"display_name": "Switchable Candidate"})
    assert registered.status_code == 201
    workspaces = client.get("/v1/auth/local-users")
    assert workspaces.status_code == 200
    assert any(item["id"] == registered.json()["id"] and item["display_name"] == "Switchable Candidate" for item in workspaces.json())


def test_local_workspace_can_be_deleted(client):
    registered = client.post("/v1/auth/register", json={"display_name": "Disposable Candidate"})
    assert registered.status_code == 201
    user = registered.json()["id"]
    created = client.post(
        "/v1/profile/facts",
        headers=headers(user=user),
        json={"key": "contact.email", "label": "Email", "value": "dispose@example.test", "sensitivity": "standard", "evidence": []},
    )
    assert created.status_code == 201
    deleted = client.post("/v1/deletion-requests", headers=headers(user=user))
    assert deleted.status_code == 200
    assert deleted.json()["status"] == "deleted"
    assert all(item["id"] != user for item in client.get("/v1/auth/local-users").json())


def test_repeatable_profile_record_can_be_retired_without_erasing_history(client):
    for key, label, value in (
        ("education.1.institution", "Institution", "Example University"),
        ("education.1.degree", "Degree", "Bachelor of Science"),
        ("certification.1.name", "Certification name", "AWS Certified AI Practitioner"),
    ):
        created = client.post(
            "/v1/profile/facts",
            headers=headers(),
            json={"key": key, "label": label, "value": value, "sensitivity": "standard", "evidence": []},
        )
        assert created.status_code == 201
        approved = client.post(
            f"/v1/profile/facts/{created.json()['id']}/approve",
            headers=headers(),
            json={"decision": "approve", "expected_version": created.json()["version"]},
        )
        assert approved.status_code == 200

    deleted = client.delete("/v1/profile/records/education/1", headers=headers())
    assert deleted.status_code == 200
    assert deleted.json()["fields"] == 2
    profile = client.get("/v1/profile", headers=headers()).json()
    assert all(not (item["key"].startswith("education.1.") and item["status"] == "approved") for item in profile["facts"])
    assert sum(item["key"] == "education.1.institution" for item in profile["facts"]) == 1

    custom = client.post(
        "/v1/profile/facts",
        headers=headers(),
        json={"key": "custom.preference", "label": "Preferred environment", "value": "Remote", "sensitivity": "standard", "evidence": []},
    )
    assert custom.status_code == 201
    approved_custom = client.post(
        f"/v1/profile/facts/{custom.json()['id']}/approve",
        headers=headers(),
        json={"decision": "approve", "expected_version": custom.json()["version"]},
    )
    assert approved_custom.status_code == 200
    assert client.delete(f"/v1/profile/facts/{custom.json()['id']}", headers=headers()).status_code == 200


def test_password_account_returns_bearer_session_and_ignores_spoofed_workspace(monkeypatch, client):
    monkeypatch.setenv("NEXTROLE_FAKE_AUTH", "false")
    monkeypatch.setenv("NEXTROLE_AUTH_SECRET", "test-secret-that-is-longer-than-thirty-two-characters")
    registered = client.post(
        "/v1/auth/register",
        json={"display_name": "Secure Candidate", "username": "secure.candidate", "password": "correct horse battery staple"},
    )
    assert registered.status_code == 201
    payload = registered.json()
    assert payload["access_token"] and payload["token_type"] == "bearer"
    token_headers = {"Authorization": f"Bearer {payload['access_token']}"}
    assert client.get("/v1/me", headers=token_headers).json()["id"] == payload["id"]
    assert client.get("/v1/profile", headers={**token_headers, "X-User-ID": "demo-user"}).status_code == 200
    assert client.get("/v1/profile").status_code == 401
    assert client.post("/v1/auth/login", json={"username": "secure.candidate", "password": "wrong password"}).status_code == 401
    logged_in = client.post("/v1/auth/login", json={"username": "SECURE.CANDIDATE", "password": "correct horse battery staple"})
    assert logged_in.status_code == 200
    assert logged_in.json()["id"] == payload["id"]


def test_password_registration_rejects_duplicate_username(monkeypatch, client):
    monkeypatch.setenv("NEXTROLE_AUTH_SECRET", "test-secret-that-is-longer-than-thirty-two-characters")
    first = client.post(
        "/v1/auth/register",
        json={"display_name": "First Candidate", "username": "duplicate.user", "password": "correct horse battery staple"},
    )
    assert first.status_code == 201
    duplicate = client.post(
        "/v1/auth/register",
        json={"display_name": "Second Candidate", "username": "duplicate.user", "password": "correct horse battery staple"},
    )
    assert duplicate.status_code == 409


def test_dashboard_and_assets_are_served(client):
    home = client.get("/")
    assert home.status_code == 200
    assert "NextRole Pilot" in home.text
    assert "Upload resume" in home.text
    assert client.get("/assets/app.js").status_code == 200


def test_fact_is_proposed_until_explicit_approval(client):
    created = client.post("/v1/profile/facts", headers=headers(), json={"key": "portfolio.website", "label": "Portfolio", "value": "https://portfolio.example.test", "sensitivity": "standard", "evidence": []})
    assert created.status_code == 201
    assert created.json()["status"] == "proposed"
    approved = client.post(f"/v1/profile/facts/{created.json()['id']}/approve", headers=headers(), json={"decision": "approve", "expected_version": 1})
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["version"] == 2


def test_bulk_approval_is_one_explicit_profile_action(client):
    client.post("/v1/profile/facts", headers=headers(), json={"key": "links.portfolio", "label": "Portfolio", "value": "https://portfolio.example.test", "sensitivity": "standard", "evidence": []})
    result = client.post("/v1/profile/facts:approve-all", headers=headers())
    assert result.status_code == 200
    assert result.json()["approved"] == 1
    profile = client.get("/v1/profile", headers=headers()).json()
    assert next(f for f in profile["facts"] if f["key"] == "links.portfolio")["status"] == "approved"


def test_candidate_can_edit_and_restore_versioned_profile_values(client):
    original = next(f for f in client.get("/v1/profile", headers=headers()).json()["facts"] if f["key"] == "location.city")
    edited = client.put(f"/v1/profile/facts/{original['id']}", headers=headers(), json={"value": "Philadelphia, PA"})
    assert edited.status_code == 200
    assert edited.json()["value"] == "Philadelphia, PA"
    assert edited.json()["version"] > original["version"]
    restored = client.post(f"/v1/profile/facts/{original['id']}:restore", headers=headers())
    assert restored.status_code == 200
    assert restored.json()["value"] == original["value"]
    active = [f for f in client.get("/v1/profile", headers=headers()).json()["facts"] if f["key"] == "location.city" and f["status"] == "approved"]
    assert len(active) == 1


def test_reapplying_current_profile_value_is_a_noop(client):
    original = next(f for f in client.get("/v1/profile", headers=headers()).json()["facts"] if f["key"] == "location.city")
    before_profile_version = client.get("/v1/me", headers=headers()).json()["profile_version"]
    response = client.put(
        f"/v1/profile/facts/{original['id']}",
        headers=headers(),
        json={"value": original["value"]},
    )
    assert response.status_code == 200
    assert response.json()["id"] == original["id"]
    assert response.json()["version"] == original["version"]
    assert client.get("/v1/me", headers=headers()).json()["profile_version"] == before_profile_version


def test_profile_setup_saves_explicit_sensitive_choices(client):
    response = client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "sponsorship.required", "label": "Sponsorship required", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "relocation.open", "label": "Open to relocation", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
    ])
    assert response.status_code == 200
    assert response.json()["saved"] == 2
    profile = client.get("/v1/profile", headers=headers()).json()["facts"]
    choices = {fact["key"]: fact for fact in profile if fact["status"] == "approved"}
    assert choices["sponsorship.required"]["value"] == "Yes"
    assert choices["sponsorship.required"]["sensitivity"] == "sensitive"


def test_at_001_direct_fact_builds_evidence_bound_fill_plan(client):
    sid = session(client)
    response = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-key-0001"), json=resolve_body([field("first_name", "First name"), field("email", "Email address")]))
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "ready_to_fill"
    assert [a["value"] for a in result["fill_plan"]["actions"]] == ["Jordan", "jordan.rivera@example.test"]
    assert all(a["evidence_ids"] for a in result["fill_plan"]["actions"])
    assert not result["interrupts"]


def test_location_heading_builds_searchable_combobox_action(client):
    sid = session(client, key="session-location-0001")
    response = client.post(
        f"/v1/application-sessions/{sid}/pages:resolve",
        headers=headers("resolve-location-0001"),
        json=resolve_body([field("location", "Location", "combobox")]),
    )
    assert response.status_code == 200
    action = response.json()["fill_plan"]["actions"][0]
    assert action["action_type"] == "choose_combobox_option"
    assert action["value"] == "Boston"


def test_explicit_no_middle_name_fills_blank_and_never_uses_full_name(client):
    saved = client.post("/v1/profile/setup", headers=headers(), json=[{"key": "identity.middle_name", "label": "Middle name", "value": "__EMPTY__", "sensitivity": "sensitive", "evidence": []}])
    assert saved.status_code == 200
    sid = session(client, key="session-middle-0001")
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-middle-0001"), json=resolve_body([field("middle", "Middle name")])).json()
    assert result["fill_plan"]["actions"][0]["value"] == ""


def test_verified_current_value_is_not_filled_again(client):
    current = field("first", "First name")
    current["current_value_summary"] = "Jordan"
    sid = session(client, key="session-current-0001")
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-current-0001"), json=resolve_body([current])).json()
    assert result["fill_plan"]["actions"] == []
    assert result["interrupts"] == []


def test_unknown_answer_can_be_saved_and_reused(client):
    question = field("join_type", "Interested to join as", "select", [{"key": "employee", "label": "Employee"}, {"key": "contractor", "label": "Contractor"}])
    sid = session(client, key="session-memory-0001")
    first = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-memory-0001"), json=resolve_body([question])).json()
    interrupt = first["interrupts"][0]
    saved = client.post(f"/v1/interrupts/{interrupt['id']}:resume", headers=headers(), json={"decision": "answer", "value": "employee", "storage_scope": "global", "expected_version": interrupt["version"]})
    assert saved.status_code == 200
    assert saved.json()["memory_update"] == "approved"
    sid2 = session(client, key="session-memory-0002")
    second = client.post(f"/v1/application-sessions/{sid2}/pages:resolve", headers=headers("resolve-memory-0002"), json=resolve_body([question])).json()
    assert second["fill_plan"]["actions"][0]["value"] == "employee"


def test_saved_answer_can_be_edited_without_creating_a_duplicate(client):
    evidence_id = client.get("/v1/profile", headers=headers()).json()["facts"][0]["id"]
    created = client.post("/v1/answers", headers=headers(), json={
        "intent": "custom.interest",
        "question_pattern": "Why are you interested in this role?",
        "value": "I am interested in the role because it matches my experience.",
        "scope": "global",
        "sensitivity": "standard",
        "evidence_ids": [evidence_id],
    })
    assert created.status_code == 201
    answer_id = created.json()["id"]

    updated = client.put(f"/v1/answers/{answer_id}", headers=headers(), json={
        "question_pattern": "What interests you about this position?",
        "value": "The position aligns with the systems I have built and the outcomes I enjoy delivering.",
    })
    assert updated.status_code == 200
    assert updated.json()["version"] == 2
    assert updated.json()["value"].startswith("The position aligns")

    answers = [answer for answer in client.get("/v1/answers", headers=headers()).json() if answer["status"] == "approved"]
    matching = [answer for answer in answers if answer["id"] == answer_id]
    assert len(matching) == 1
    assert matching[0]["question_pattern"] == "What interests you about this position?"


def test_at_002_unknown_required_question_interrupts(client):
    sid = session(client)
    response = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-key-0002"), json=resolve_body([field("secret", "What is your favorite operating system?")]))
    result = response.json()
    assert result["fill_plan"]["actions"] == []
    assert result["interrupts"][0]["type"] == "missing_fact"


@pytest.mark.anyio
async def test_ai_drafts_interest_narrative_for_candidate_review(client, monkeypatch):
    from apps.api.nextrole.main import gateway

    monkeypatch.setattr(gateway, "api_key", "test-key")

    async def draft(_question, _job_title, _employer, _evidence, max_chars=500):
        from apps.api.nextrole.model_gateway import QuestionDecision

        return QuestionDecision(
            field_id="narrative",
            status="answered",
            value="I am interested because my approved backend engineering experience aligns with this role.",
            evidence_keys=["experience.1.title"],
            confidence=0.9,
            reason="Grounded in approved experience",
        )

    monkeypatch.setattr(gateway, "generate_narrative", draft)
    client.post("/v1/profile/facts", headers=headers(), json={"key": "experience.1.title", "label": "Role", "value": "Senior Engineer", "sensitivity": "standard", "evidence": []})
    client.post("/v1/profile/facts:approve-all", headers=headers())
    sid = session(client, key="session-narrative-0001")
    result = client.post(
        f"/v1/application-sessions/{sid}/pages:resolve",
        headers=headers("resolve-narrative-0001"),
        json=resolve_body([field("why", "Why are you interested in this role?", "textarea")]),
    ).json()
    assert result["fill_plan"]["actions"] == []
    assert result["interrupts"][0]["type"] == "narrative_review"
    assert result["interrupts"][0]["suggested_value"].startswith("I am interested")


def test_narrative_fallback_uses_session_role_context(client):
    saved = client.post(
        "/v1/profile/setup",
        headers=headers(),
        json=[
            {"key": "experience.1.title", "label": "Role", "value": "Senior Engineer", "sensitivity": "standard", "evidence": []},
            {"key": "experience.1.employer", "label": "Company", "value": "Example Systems", "sensitivity": "standard", "evidence": []},
            {"key": "experience.1.responsibilities", "label": "Responsibilities", "value": "Built reliable APIs", "sensitivity": "standard", "evidence": []},
        ],
    )
    assert saved.status_code == 200
    sid = session(client, key="session-narrative-fallback-0001")
    result = client.post(
        f"/v1/application-sessions/{sid}/pages:resolve",
        headers=headers("resolve-narrative-fallback-0001"),
        json=resolve_body([field("why", "Why are you interested in this role?", "textarea")]),
    ).json()
    interrupt = result["interrupts"][0]
    assert interrupt["type"] == "narrative_review"
    assert interrupt["suggestion_source"] == "deterministic"
    assert "the Engineer" in interrupt["suggested_value"]
    assert "Senior Engineer at Example Systems" in interrupt["suggested_value"]


def test_saved_narrative_answer_becomes_fill_action_on_next_scan(client):
    saved = client.post(
        "/v1/profile/setup",
        headers=headers(),
        json=[{"key": "experience.1.title", "label": "Role", "value": "Senior Engineer", "sensitivity": "standard", "evidence": []}],
    )
    assert saved.status_code == 200
    question = field("why", "Why are you interested in this role?", "textarea")
    sid = session(client, key="session-narrative-memory-0001")
    first = client.post(
        f"/v1/application-sessions/{sid}/pages:resolve",
        headers=headers("resolve-narrative-memory-0001"),
        json=resolve_body([question]),
    ).json()
    interrupt = first["interrupts"][0]
    answer = interrupt["suggested_value"]
    remembered = client.post(
        f"/v1/interrupts/{interrupt['id']}:resume",
        headers=headers(),
        json={"decision": "answer", "value": answer, "storage_scope": "global", "expected_version": interrupt["version"]},
    )
    assert remembered.status_code == 200
    sid2 = session(client, key="session-narrative-memory-0002")
    second = client.post(
        f"/v1/application-sessions/{sid2}/pages:resolve",
        headers=headers("resolve-narrative-memory-0002"),
        json=resolve_body([question]),
    ).json()
    assert second["interrupts"] == []
    assert second["fill_plan"]["actions"][0]["value"] == answer
    assert second["fill_plan"]["actions"][0]["requires_review"] is True


def test_unknown_optional_field_is_left_blank_without_repeated_prompt(client):
    sid = session(client, key="session-optional-0001")
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-optional-0001"), json=resolve_body([field("address2", "Address line 2", required=False)])).json()
    assert result["fill_plan"]["actions"] == []
    assert result["interrupts"] == []


def test_at_004_and_005_sensitive_questions_always_interrupt(client):
    sid = session(client)
    fields = [field("auth", "Are you legally authorized to work in the United States?", "select", [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}]), field("gender", "Gender", "select", [{"key": "decline", "label": "Decline to self-identify"}])]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-key-0003"), json=resolve_body(fields)).json()
    assert result["fill_plan"]["actions"] == []
    assert [x["type"] for x in result["interrupts"]] == ["sensitive_answer", "sensitive_answer"]


def test_explicit_candidate_policy_choices_fill_without_model_variability(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "sponsorship.required", "label": "Sponsorship", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "export_control.us_person", "label": "U.S. person", "value": "No", "sensitivity": "sensitive", "evidence": []},
        {"key": "export_control.embargoed_country", "label": "Embargoed citizenship", "value": "No", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.veteran_status", "label": "Veteran status", "value": "I am not a veteran", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.gender", "label": "Gender", "value": "Male", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.race", "label": "Race", "value": "Asian", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.disability_status", "label": "Disability", "value": "No, I don't have a disability and have not had one in the past", "sensitivity": "sensitive", "evidence": []},
        {"key": "employment.history_complete", "label": "Employment history complete", "value": "Yes", "sensitivity": "standard", "evidence": []},
        {"key": "experience.1.employer", "label": "Employer", "value": "CGI Inc.", "sensitivity": "standard", "evidence": []},
    ])
    sid = session(client, key="session-explicit-policy")
    fields = [
        field("sponsor", "Will you require sponsorship now or in the future?", "radio", [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}]),
        field("usperson", "Which option describes your U.S. person status?", "radio", [{"key": "us", "label": "I am a U.S. person"}, {"key": "embargoed", "label": "I am a citizen of Cuba, Iran, North Korea, or Syria AND I am NOT a U.S. person"}, {"key": "other", "label": "None of the above; I am a citizen of a different country"}]),
        field("veteran", "Veteran Status", "radio", [{"key": "protected", "label": "I am a protected veteran"}, {"key": "unprotected-veteran", "label": "I identify as a veteran, just not a protected veteran"}, {"key": "not-veteran", "label": "I am not a veteran"}]),
        field("pwc", "Have you previously worked at, or are you currently working at PricewaterhouseCoopers (PwC)?", "radio", [{"key": "yes", "label": "Yes - I have previously worked at, or am currently working at PwC"}, {"key": "no", "label": "No - I have never been employed by PwC"}]),
        field("gender", "Gender", "radio", [{"key": "male", "label": "Male"}, {"key": "female", "label": "Female"}, {"key": "decline", "label": "Decline to self-identify"}]),
        field("race", "Race", "radio", [{"key": "hispanic", "label": "Hispanic or Latino"}, {"key": "asian", "label": "Asian (Not Hispanic or Latino)"}]),
        field("disability", "Disability Status", "radio", [{"key": "yes", "label": "Yes, I have a disability, or have had one in the past"}, {"key": "no", "label": "No, I don't have a disability and have not had one in the past"}]),
    ]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-explicit-policy"), json=resolve_body(fields)).json()
    assert {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]} == {"sponsor": "yes", "usperson": "other", "veteran": "not-veteran", "pwc": "no", "gender": "male", "race": "asian", "disability": "no"}
    assert result["interrupts"] == []

    # A rescan must compare the page with the approved profile. Merely having a
    # radio selected is not sufficient when the selected answer is wrong.
    wrong_fields = [
        field("sponsor-wrong", "Will you require sponsorship now or in the future?", "radio", [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}]),
        field("usperson-wrong", "Which option describes your U.S. person status?", "radio", [{"key": "us", "label": "I am a U.S. person"}, {"key": "other", "label": "None of the above; I am a citizen of a different country"}]),
    ]
    wrong_fields[0]["current_value_summary"] = "no"
    wrong_fields[1]["current_value_summary"] = "us"
    wrong_sid = session(client, key="session-explicit-policy-wrong")
    corrected = client.post(f"/v1/application-sessions/{wrong_sid}/pages:resolve", headers=headers("resolve-explicit-policy-wrong"), json=resolve_body(wrong_fields)).json()
    assert {action["field_id"]: action["value"] for action in corrected["fill_plan"]["actions"]} == {"sponsor-wrong": "yes", "usperson-wrong": "other"}


def test_user_initiated_fill_selects_checkbox_acknowledgements(client):
    sid = session(client, key="session-ack-checkbox")
    acknowledgements = [
        field("eeo-ack", "I have clicked, read and understood the EEO statement.", "checkbox"),
        field("race-ack", "I have clicked, read and understood the Definitions Of Race And Ethnicity Categories.", "checkbox"),
        field("veteran-ack", "I have clicked, read and understood the Definitions Of Protected Veterans Categories.", "checkbox"),
        field("disability-ack", "I have clicked, read and understood the Voluntary Self-Identification Of Disability.", "checkbox"),
    ]
    for acknowledgement in acknowledgements:
        acknowledgement["current_value_summary"] = "false"
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-ack-checkbox"), json=resolve_body(acknowledgements)).json()
    assert {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]} == {field_id: True for field_id in ("eeo-ack", "race-ack", "veteran-ack", "disability-ack")}
    assert all(action["action_type"] == "toggle_checkbox" for action in result["fill_plan"]["actions"])
    assert result["interrupts"] == []


def test_ust_full_page_answers_are_resolved_in_one_plan(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "address.line1", "label": "Address line 1", "value": "1433 Bear Creek Ln", "sensitivity": "standard", "evidence": []},
        {"key": "location.city", "label": "City", "value": "Erie", "sensitivity": "standard", "evidence": []},
        {"key": "location.postal_code", "label": "Postal code", "value": "16509", "sensitivity": "standard", "evidence": []},
        {"key": "employment.type_preference", "label": "Employment preference", "value": "Contract or Full-time", "sensitivity": "standard", "evidence": []},
        {"key": "employment.history_complete", "label": "Employment history complete", "value": "Yes", "sensitivity": "standard", "evidence": []},
        {"key": "experience.1.employer", "label": "Employer", "value": "CGI Inc.", "sensitivity": "standard", "evidence": []},
        {"key": "work_authorization.us", "label": "US work authorization", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.gender", "label": "Gender", "value": "Male", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.race", "label": "Race", "value": "Asian", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.veteran_status", "label": "Veteran", "value": "I am not a veteran", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.disability_status", "label": "Disability", "value": "No, I do not have a disability and have not had one in the past", "sensitivity": "sensitive", "evidence": []},
    ])
    sid = session(client, key="session-ust-complete")
    fields = [
        field("address", "Address Line 1"), field("city", "City", "combobox"), field("zip", "Postal code"),
        field("join", "Interested to join UST as", "select", [{"key": "regular", "label": "Regular Full-time"}, {"key": "contract", "label": "Contract"}, {"key": "both", "label": "Contract or Full-time"}]),
        field("worked", "Have you worked for UST in the past?", "radio", [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}]),
        field("auth", "Are you legally authorized to work in the country for which you are applying?", "radio", [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}]),
        field("race-ack", "I have clicked, read and understood the Definitions Of Race And Ethnicity Categories.", "checkbox"),
        field("race", "Race And Ethnicity", "radio", [{"key": "white", "label": "White"}, {"key": "asian", "label": "Asian (Not Hispanic or Latino)"}]),
        field("veteran-ack", "I have clicked, read and understood the Definitions Of Protected Veterans Categories.", "checkbox"),
        field("veteran", "Veteran Status", "radio", [{"key": "protected", "label": "I am a protected veteran"}, {"key": "not-veteran", "label": "I am not a veteran"}]),
        field("disability-ack", "I have clicked, read and understood the Voluntary Self-Identification Of Disability.", "checkbox"),
        field("disability", "Disability Information", "radio", [{"key": "yes", "label": "Yes, I have a disability"}, {"key": "no", "label": "No, I do not have a disability and have not had one in the past"}]),
    ]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-ust-complete"), json=resolve_body(fields)).json()
    values = {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]}
    assert values == {"address": "1433 Bear Creek Ln", "city": "Erie", "zip": "16509", "join": "both", "worked": "no", "auth": "yes", "race-ack": True, "race": "asian", "veteran-ack": True, "veteran": "not-veteran", "disability-ack": True, "disability": "no"}
    assert result["interrupts"] == []


def test_custom_dropdown_defaults_and_repeater_records_use_profile_evidence(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "contact.phone_type", "label": "Phone device type", "value": "Mobile - Personal", "sensitivity": "standard", "evidence": []},
        {"key": "location.region", "label": "State", "value": "PA", "sensitivity": "standard", "evidence": []},
        {"key": "application.source", "label": "Source", "value": "LinkedIn", "sensitivity": "standard", "evidence": []},
        {"key": "links.website", "label": "Website", "value": "https://www.linkedin.com/in/sandeep-kumar-genai/", "sensitivity": "standard", "evidence": []},
        {"key": "experience.1.employer", "label": "Employer", "value": "CGI Inc.", "sensitivity": "standard", "evidence": []},
        {"key": "experience.1.title", "label": "Title", "value": "Technical Architect", "sensitivity": "standard", "evidence": []},
        {"key": "experience.1.start_date", "label": "Start", "value": "2023-08", "sensitivity": "standard", "evidence": []},
        {"key": "experience.1.end_date", "label": "End", "value": "Present", "sensitivity": "standard", "evidence": []},
        {"key": "education.1.degree", "label": "Degree", "value": "B.Tech", "sensitivity": "standard", "evidence": []},
    ])
    sid = session(client, key="session-custom-repeaters")
    fields = [
        field("phone-type", "Phone Device Type", "combobox"), field("state", "State", "combobox"), field("source", "How Did You Hear About Us?", "combobox"),
        field("company", "Work Experience #1 — Company"), field("title", "Work Experience #1 — Job Title"),
        field("start-month", "Work Experience #1 — Start Date Month", "select", [{"key": "8", "label": "August"}, {"key": "9", "label": "September"}]),
        field("start-year", "Work Experience #1 — Start Date Year", "select", [{"key": "2023", "label": "2023"}, {"key": "2024", "label": "2024"}]),
        field("current", "Work Experience #1 — I currently work here", "checkbox"),
        field("degree", "Education #1 — Degree", "combobox", [{"key": "bachelors", "label": "Bachelors"}, {"key": "masters", "label": "Masters"}]),
        field("website", "Website #1 — Website URL"),
    ]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-custom-repeaters"), json=resolve_body(fields)).json()
    values = {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]}
    assert values == {"phone-type": "Mobile - Personal", "state": "Pennsylvania", "source": "LinkedIn", "company": "CGI Inc.", "title": "Technical Architect", "start-month": "8", "start-year": "2023", "current": True, "degree": "bachelors", "website": "https://www.linkedin.com/in/sandeep-kumar-genai/"}
    assert result["interrupts"] == []


def test_workday_questions_use_supported_facts_and_ask_only_for_unknowns(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "employment.type_preference", "label": "Employment preference", "value": "Contract or Full-time", "sensitivity": "standard", "evidence": []},
        {"key": "education.1.degree", "label": "Degree", "value": "B.Tech", "sensitivity": "standard", "evidence": []},
        {"key": "education.1.end_date", "label": "Graduation", "value": "2011", "sensitivity": "standard", "evidence": []},
        {"key": "work_authorization.us", "label": "Authorized to work", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "sponsorship.required", "label": "Sponsorship", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "work_authorization.description", "label": "Work authorization description", "value": "H-1B (I-140 approved)", "sensitivity": "sensitive", "evidence": []},
    ])
    sid = session(client, key="session-workday-questions")
    fields = [
        field("full-time", "I am looking for the following kind of employment? — Full Time", "checkbox"),
        field("part-time", "I am looking for the following kind of employment? — Part Time", "checkbox"),
        field("internship", "I am looking for the following kind of employment? — Internship", "checkbox"),
        field("adult", "Are you 18 or older?", "combobox"),
        field("school", "Have you received at least a high school diploma or G.E.D.?", "combobox"),
        field("auth", "Are you authorized to work in the U.S.?", "combobox"),
        field("sponsor", "Will you now or in the future require sponsorship for employment visa status?", "combobox"),
        field("auth-description", "Work Authorization Description (Optional)", "text", required=False),
        field("relatives", "Do you have relatives who work for our company?", "combobox"),
        field("salary", "What is your desired salary range?", "text"),
        field("overtime", "Will you work overtime if required?", "combobox"),
        field("terminated", "Have you ever been terminated from employment or asked to resign by any employer?", "combobox"),
        field("available", "Availability/Start Date", "date"),
    ]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-workday-questions"), json=resolve_body(fields)).json()
    values = {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]}
    assert values == {"full-time": True, "part-time": False, "internship": False, "adult": "Yes", "school": "Yes", "auth": "Yes", "sponsor": "Yes", "auth-description": "H-1B (I-140 approved)"}
    assert {item["field_id"] for item in result["interrupts"]} == {"relatives", "salary", "overtime", "terminated", "available"}


def test_workday_saved_answers_and_demographic_checkbox_group_are_filled(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "personal.relatives_at_company", "label": "Relatives", "value": "No", "sensitivity": "sensitive", "evidence": []},
        {"key": "compensation.desired_range", "label": "Desired salary", "value": "200000", "sensitivity": "sensitive", "evidence": []},
        {"key": "employment.overtime_willing", "label": "Overtime", "value": "Yes", "sensitivity": "standard", "evidence": []},
        {"key": "employment.termination_history", "label": "Termination history", "value": "No", "sensitivity": "sensitive", "evidence": []},
        {"key": "availability.start_date", "label": "Availability", "value": "Next day", "sensitivity": "standard", "evidence": []},
        {"key": "demographic.gender", "label": "Gender", "value": "Male", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.race", "label": "Race", "value": "Asian (Not Hispanic or Latino)", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.veteran_status", "label": "Veteran", "value": "I am not a veteran", "sensitivity": "sensitive", "evidence": []},
    ])
    sid = session(client, key="session-workday-demographics")
    fields = [
        field("relatives", "Do you have relatives who work for our company?", "combobox"),
        field("salary", "What is your desired salary range for the position you are applying to?", "text"),
        field("overtime", "Will you work overtime if required?", "combobox"),
        field("terminated", "Have you ever been terminated from employment or asked to resign by any employer?", "combobox"),
        field("available", "Availability/Start Date", "date"),
        field("available-text", "Available Start Date", "text"),
        field("gender", "Please select your gender.", "combobox"),
        field("hispanic", "Are you Hispanic or Latino?", "combobox"),
        field("veteran", "Please select your veteran status.", "combobox"),
        field("race-asian", "Asian (Not Hispanic or Latino) (United States of America)", "checkbox"),
        field("race-american-indian", "American Indian or Alaska Native (Not Hispanic or Latino) (United States of America)", "checkbox"),
        field("race-black", "Black or African American (Not Hispanic or Latino) (United States of America)", "checkbox"),
        field("race-decline", "Declined to Provide (United States of America)", "checkbox"),
        field("race-hispanic", "Hispanic or Latino (United States of America)", "checkbox"),
        field("race-pacific", "Native Hawaiian or Other Pacific Islander (Not Hispanic or Latino) (United States of America)", "checkbox"),
        field("race-two", "Two or More Races (Not Hispanic or Latino) (United States of America)", "checkbox"),
        field("race-white", "White (Not Hispanic or Latino) (United States of America)", "checkbox"),
    ]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-workday-demographics"), json=resolve_body(fields)).json()
    values = {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]}
    assert values["relatives"] == "No"
    assert values["salary"] == "200000"
    assert values["overtime"] == "Yes"
    assert values["terminated"] == "No"
    assert values["available"] == (datetime.now().date() + timedelta(days=1)).isoformat()
    assert values["available-text"] == (datetime.now().date() + timedelta(days=1)).strftime("%m/%d/%Y")
    assert values["gender"] == "Male"
    assert values["hispanic"] == "No"
    assert values["veteran"] == "I am not a veteran"
    assert values["race-asian"] is True
    assert all(values[field_id] is False for field_id in ("race-american-indian", "race-black", "race-decline", "race-hispanic", "race-pacific", "race-two", "race-white"))
    assert result["interrupts"] == []


def test_workday_demographic_rescan_accepts_qualified_labels_and_corrects_wrong_choices(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "demographic.gender", "label": "Gender", "value": "Male", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.race", "label": "Race", "value": "Asian", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.veteran_status", "label": "Veteran", "value": "I am not a veteran", "sensitivity": "sensitive", "evidence": []},
    ])

    correct = [
        field("gender", "Please select your gender.", "combobox", [{"key": "opaque-male", "label": "Male"}, {"key": "opaque-female", "label": "Female"}]),
        field("ethnicity", "Please select ethnicity which most accurately describes how you identify yourself.", "combobox", [{"key": "opaque-asian", "label": "Asian (Not Hispanic or Latino) (United States of America)"}]),
        field("veteran", "Please select veteran status which most accurately describes how you identify yourself.", "combobox", [{"key": "opaque-protected", "label": "I identify as a protected veteran"}, {"key": "opaque-not-veteran", "label": "I AM NOT A VETERAN"}]),
    ]
    correct[0]["current_value_summary"] = "Male"
    correct[1]["current_value_summary"] = "Asian (Not Hispanic or Latino) (United States of America)"
    correct[2]["current_value_summary"] = "I AM NOT A VETERAN"

    correct_sid = session(client, key="session-workday-qualified-current")
    resolved = client.post(
        f"/v1/application-sessions/{correct_sid}/pages:resolve",
        headers=headers("resolve-workday-qualified-current"),
        json=resolve_body(correct),
    ).json()
    assert resolved["fill_plan"]["actions"] == []
    assert resolved["interrupts"] == []

    wrong = [
        field("gender", "Please select your gender.", "combobox"),
        field("ethnicity", "Please select ethnicity which most accurately describes how you identify yourself.", "combobox"),
        field("veteran", "Please select veteran status which most accurately describes how you identify yourself.", "combobox"),
    ]
    wrong[0]["current_value_summary"] = "Female"
    wrong[1]["current_value_summary"] = "American Indian or Alaska Native (Not Hispanic or Latino) (United States of America)"
    wrong[2]["current_value_summary"] = "I IDENTIFY AS ONE OR MORE OF THE CLASSIFICATIONS OF PROTECTED VETERANS LISTED ABOVE"

    wrong_sid = session(client, key="session-workday-wrong-current")
    correction = client.post(
        f"/v1/application-sessions/{wrong_sid}/pages:resolve",
        headers=headers("resolve-workday-wrong-current"),
        json=resolve_body(wrong),
    ).json()
    assert {action["field_id"]: action["value"] for action in correction["fill_plan"]["actions"]} == {
        "gender": "Male",
        "ethnicity": "Asian",
        "veteran": "I am not a veteran",
    }
    assert correction["interrupts"] == []


def test_generic_required_date_uses_today_in_native_and_workday_formats(client):
    sid = session(client, key="session-current-date")
    fields = [field("native-date", "Date", "date"), field("workday-date", "Date", "text")]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-current-date"), json=resolve_body(fields)).json()
    values = {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]}
    assert values == {"native-date": datetime.now().date().isoformat(), "workday-date": datetime.now().date().strftime("%m/%d/%Y")}
    assert result["interrupts"] == []


def test_greenhouse_affirmation_family_and_hispanic_are_resolved(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "personal.relatives_at_company", "label": "Relatives at employer", "value": "No", "sensitivity": "sensitive", "evidence": []},
        {"key": "demographic.race", "label": "Race", "value": "Asian", "sensitivity": "sensitive", "evidence": []},
    ])
    sid = session(client, key="session-greenhouse-known")
    fields = [
        field("family", "Do you have any family members or people you have close relationships with who work for Accenture Federal Services?", "select", [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}]),
        field("affirm", "Affirmation", "select", [{"key": "agree", "label": "I agree"}, {"key": "decline", "label": "I do not agree"}]),
        field("hispanic", "Are you Hispanic/Latino?", "select", [{"key": "yes", "label": "Yes"}, {"key": "no", "label": "No"}, {"key": "decline", "label": "Decline to self-identify"}]),
    ]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-greenhouse-known"), json=resolve_body(fields)).json()
    assert {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]} == {"family": "no", "affirm": "agree", "hispanic": "no"}
    assert result["interrupts"] == []


def test_phenom_country_phone_country_and_contract_sized_label(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "contact.country_phone_code", "label": "Country phone code", "value": "United States (+1)", "sensitivity": "standard", "evidence": []},
        {"key": "location.country", "label": "Country", "value": "US", "sensitivity": "standard", "evidence": []},
    ])
    sid = session(client, key="session-phenom-contract")
    fields = [
        field("phone-code", "Country Phone Code", "combobox"),
        field("country", "Country", "combobox"),
        field("privacy", ("Accept Privacy Notice " + "consent processing data " * 30)[:500], "checkbox"),
    ]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-phenom-contract"), json=resolve_body(fields)).json()
    assert {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]} == {"phone-code": "United States (+1)", "country": "United States", "privacy": True}
    assert result["interrupts"] == []


def test_optional_cover_letter_never_receives_the_resume(client):
    sid = session(client, key="session-file-roles")
    fields = [field("resume", "Resume/CV", "file"), field("cover", "Cover Letter", "file", required=False)]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-file-roles"), json=resolve_body(fields)).json()
    assert result["fill_plan"]["actions"] == []
    assert {item["field_id"] for item in result["interrupts"]} == {"resume"}


def test_password_fields_are_manual_and_validate_presence_without_secret_value(client):
    sid = session(client, key="session-password-presence")
    missing = field("password", "Create Password", "text")
    missing["sensitivity_hint"] = "password"
    provided = field("confirm", "Confirm Password", "text")
    provided["sensitivity_hint"] = "password"
    provided["current_value_summary"] = "provided"
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-password-presence"), json=resolve_body([missing, provided])).json()
    assert result["fill_plan"]["actions"] == []
    assert {item["field_id"] for item in result["interrupts"]} == {"password"}


def test_xylem_workday_question_wording_uses_approved_profile_answers(client):
    client.post("/v1/profile/setup", headers=headers(), json=[
        {"key": "work_authorization.us", "label": "Work authorization", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "sponsorship.required", "label": "Sponsorship", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "identity.age_18_or_older", "label": "Age 18 or older", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "relocation.open", "label": "Open to relocation", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
        {"key": "compensation.desired_range", "label": "Desired salary", "value": "200000", "sensitivity": "sensitive", "evidence": []},
    ])
    sid = session(client, key="session-xylem-workday")
    fields = [
        field("eligible", "Are you eligible to work in the country in which this position is located?", "combobox"),
        field("visa", "Will you need support for a work visa and residence permit now or in the future?", "combobox"),
        field("adult", "Are you over 18 years of age?", "combobox"),
        field("relocate", "Are you willing/able to relocate to site location for this position?", "combobox"),
        field("salary", "What is your desired annual salary?", "text"),
    ]
    result = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-xylem-workday"), json=resolve_body(fields)).json()
    assert {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]} == {"eligible": "Yes", "visa": "Yes", "adult": "Yes", "relocate": "Yes", "salary": "200000"}
    assert result["interrupts"] == []


def test_origin_binding_and_cross_user_access(client):
    sid = session(client)
    wrong_origin = resolve_body([field("email", "Email")]); wrong_origin["page"]["origin"] = "http://evil.test"; wrong_origin["page"]["url"] = "http://evil.test/apply"
    assert client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-key-evil"), json=wrong_origin).status_code == 409
    assert client.get(f"/v1/application-sessions/{sid}", headers=headers(user="other-user")).status_code == 404


def test_idempotent_session_creation(client):
    first = client.post("/v1/application-sessions", headers=headers("same-key-0001"), json={"origin": ORIGIN}).json()
    second = client.post("/v1/application-sessions", headers=headers("same-key-0001"), json={"origin": ORIGIN}).json()
    assert first == second


def test_at_012_tampered_results_and_page_change_are_rejected(client):
    sid = session(client)
    resolved = client.post(f"/v1/application-sessions/{sid}/pages:resolve", headers=headers("resolve-key-0004"), json=resolve_body([field("email", "Email")])).json()
    plan = resolved["fill_plan"]
    body = {"plan_hash": "tampered", "idempotency_key": "result-key-0001", "results": []}
    assert client.post(f"/v1/fill-plans/{plan['id']}/results", headers=headers(), json=body).status_code == 409
    action = plan["actions"][0]
    body = {"plan_hash": plan["plan_hash"], "idempotency_key": "result-key-0002", "results": [{"action_id": action["action_id"], "field_id": action["field_id"], "status": "filled", "read_back": action["value"], "page_fingerprint": "changed-page"}]}
    assert client.post(f"/v1/fill-plans/{plan['id']}/results", headers=headers(), json=body).status_code == 409


def test_job_scoring_and_supervised_queue_never_authorize_submit(client):
    jobs = client.get("/v1/jobs", headers=headers()).json()
    best = max(jobs, key=lambda j: j["match"]["score"])
    assert best["match"]["components"]["skills"] > 0
    queued = client.post("/v1/application-queue", headers=headers(), json={"job_id": best["id"], "authorized": True})
    assert queued.status_code == 201
    preflight = client.post(f"/v1/application-queue/{queued.json()['id']}:preflight", headers=headers()).json()
    assert preflight["allowed_to_open_and_fill"] is True
    assert preflight["allowed_to_submit"] is False
    assert "final_submission_requires_candidate" in preflight["reasons"]


def test_export_is_tenant_scoped(client):
    export = client.post("/v1/exports", headers=headers()).json()
    assert export["user_id"] == "demo-user"
    assert all(f["user_id"] == "demo-user" for f in export["profile_facts"])
