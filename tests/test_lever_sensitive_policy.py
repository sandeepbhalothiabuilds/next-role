ORIGIN = "https://jobs.lever.test"


def headers(key=None):
    result = {"X-User-ID": "demo-user"}
    if key:
        result["Idempotency-Key"] = key
    return result


def field(field_id, question, control, options, *, required=False, current=None):
    return {
        "field_id": field_id,
        "control": control,
        "accessible_name": question,
        "section_path": ["Application", "Voluntary Self-Identification Survey"],
        "required": required,
        "current_value_summary": current,
        "options": [{"key": option, "label": option} for option in options],
        "validation": {},
        "target": {
            "role": control,
            "accessible_name": question,
            "stable_id": field_id,
            "field_name": field_id,
            "section_path": ["Application", "Voluntary Self-Identification Survey"],
        },
        "frame_origin": ORIGIN,
        "frame_supported": True,
    }


def test_lever_sensitive_groups_use_only_explicit_candidate_facts(client):
    setup = client.post(
        "/v1/profile/setup",
        headers=headers(),
        json=[
            {"key": "work_authorization.us", "label": "Authorized to work in the U.S.", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
            {"key": "sponsorship.required", "label": "Sponsorship required", "value": "Yes", "sensitivity": "sensitive", "evidence": []},
            {"key": "demographic.pronouns", "label": "Pronouns", "value": "He/him", "sensitivity": "sensitive", "evidence": []},
            {"key": "demographic.gender", "label": "Gender", "value": "Male", "sensitivity": "sensitive", "evidence": []},
            {"key": "demographic.lgbtq", "label": "LGBTQ+ community", "value": "No", "sensitivity": "sensitive", "evidence": []},
            {"key": "demographic.race", "label": "Race / ethnicity", "value": "Asian", "sensitivity": "sensitive", "evidence": []},
            {"key": "demographic.veteran_status", "label": "Veteran status", "value": "I am not a veteran", "sensitivity": "sensitive", "evidence": []},
            {"key": "demographic.disability_status", "label": "Disability status", "value": "No, I don't have a disability and have not had one in the past", "sensitivity": "sensitive", "evidence": []},
        ],
    )
    assert setup.status_code == 200

    race_asian = (
        "Asian (not Hispanic or Latino): A person having origins in any of the original "
        "peoples of the Far East, Southeast Asia or the Indian subcontinent, including, for "
        "example, Cambodia, China, India, Japan, Korea, Malaysia, Pakistan, the Philippine "
        "Islands, Thailand, and Vietnam"
    )
    disability_no = "No, I Don’t Have A Disability, Or A History/Record Of Having A Disability"
    fields = [
        field("authorization", "Are you legally authorized to work in the US for our company?", "radio", ["Yes", "No"], required=True),
        field("sponsorship", "Do you now, or will you in the future, require sponsorship for employment visa status (e.g., H-1B visa status, etc.) to work legally for our Company in the United States?", "radio", ["Yes", "No"], required=True),
        field("pronouns-he", "Pronouns — He/him", "checkbox", [], current="false"),
        field("pronouns-she", "Pronouns — She/her", "checkbox", [], current="true"),
        field("gender", "Gender Identity", "radio", ["Female", "Male ", "Gender non-binary", "Not Listed", "Prefer not to disclose"]),
        field("lgbtq", "Do you identify as a member of the LGBTQ+ Community?", "radio", ["Yes", "No", "Prefer not to disclose"]),
        field("race", "Race/Ethnicity", "radio", ["Hispanic or Latine", race_asian, "Prefer not to disclose"]),
        field("veteran", "Veteran Status", "radio", ["I am a veteran", "I am not a veteran", "Prefer not to disclose"]),
        field("disability", "Disability", "radio", ["Yes, I Have A Disability, Or Have A History/Record Of Having A Disability", disability_no, "I Don’t Wish To Answer"]),
    ]
    session = client.post(
        "/v1/application-sessions",
        headers=headers("lever-sensitive-session"),
        json={"origin": ORIGIN, "job_title": "AI Solutions Specialist", "employer": "Example"},
    ).json()["id"]
    response = client.post(
        f"/v1/application-sessions/{session}/pages:resolve",
        headers=headers("lever-sensitive-resolve"),
        json={
            "page": {
                "origin": ORIGIN,
                "url": f"{ORIGIN}/apply",
                "title": "Apply",
                "page_fingerprint": "lever-page-001",
                "scan_nonce": "lever-nonce-001",
                "adapter": "lever",
            },
            "fields": fields,
        },
    )
    assert response.status_code == 200
    result = response.json()
    values = {action["field_id"]: action["value"] for action in result["fill_plan"]["actions"]}
    assert values == {
        "authorization": "Yes",
        "sponsorship": "Yes",
        "pronouns-he": True,
        "pronouns-she": False,
        "gender": "Male ",
        "lgbtq": "No",
        "race": race_asian,
        "veteran": "I am not a veteran",
        "disability": disability_no,
    }
    assert result["interrupts"] == []


def test_lgbtq_question_stays_unresolved_without_candidate_declaration(client):
    question = field(
        "lgbtq",
        "Do you identify as a member of the LGBTQ+ Community?",
        "radio",
        ["Yes", "No", "Prefer not to disclose"],
        required=True,
    )
    session = client.post(
        "/v1/application-sessions",
        headers=headers("lever-lgbtq-session"),
        json={"origin": ORIGIN, "job_title": "AI Solutions Specialist", "employer": "Example"},
    ).json()["id"]
    result = client.post(
        f"/v1/application-sessions/{session}/pages:resolve",
        headers=headers("lever-lgbtq-resolve"),
        json={
            "page": {
                "origin": ORIGIN,
                "url": f"{ORIGIN}/apply",
                "title": "Apply",
                "page_fingerprint": "lever-page-002",
                "scan_nonce": "lever-nonce-002",
                "adapter": "lever",
            },
            "fields": [question],
        },
    ).json()
    assert result["fill_plan"]["actions"] == []
    assert result["interrupts"][0]["type"] == "sensitive_answer"

    interrupt = result["interrupts"][0]
    saved = client.post(
        f"/v1/interrupts/{interrupt['id']}:resume",
        headers=headers(),
        json={"decision": "answer", "value": "No", "storage_scope": "global", "expected_version": interrupt["version"]},
    )
    assert saved.status_code == 200
    profile = client.get("/v1/profile", headers=headers()).json()
    approved = {item["key"]: item["value"] for item in profile["facts"] if item["status"] == "approved"}
    assert approved["demographic.lgbtq"] == "No"

    learned = client.post(
        f"/v1/application-sessions/{session}/pages:resolve",
        headers=headers("lever-lgbtq-resolve-after-answer"),
        json={
            "page": {
                "origin": ORIGIN,
                "url": f"{ORIGIN}/apply",
                "title": "Apply",
                "page_fingerprint": "lever-page-002",
                "scan_nonce": "lever-nonce-002-after-answer",
                "adapter": "lever",
            },
            "fields": [question],
        },
    ).json()
    assert {item["field_id"]: item["value"] for item in learned["fill_plan"]["actions"]} == {"lgbtq": "No"}
    assert learned["interrupts"] == []


def test_opaque_ats_identifiers_are_never_sent_to_reusable_memory(client):
    opaque = field(
        "opaque-auth",
        "cards[282ba1e0-8fe2-448c-8c6f-aa2d5471fbf2][field0]",
        "radio",
        ["Yes", "No"],
        required=True,
    )
    session = client.post(
        "/v1/application-sessions",
        headers=headers("lever-opaque-session"),
        json={"origin": ORIGIN, "job_title": "AI Solutions Specialist", "employer": "Example"},
    ).json()["id"]
    result = client.post(
        f"/v1/application-sessions/{session}/pages:resolve",
        headers=headers("lever-opaque-resolve"),
        json={
            "page": {
                "origin": ORIGIN,
                "url": f"{ORIGIN}/apply",
                "title": "Apply",
                "page_fingerprint": "lever-page-opaque",
                "scan_nonce": "lever-nonce-opaque",
                "adapter": "lever",
            },
            "fields": [opaque],
        },
    ).json()
    assert result["fill_plan"]["actions"] == []
    assert result["interrupts"][0]["type"] == "unsupported_control"
    interrupt = result["interrupts"][0]
    rejected = client.post(
        f"/v1/interrupts/{interrupt['id']}:resume",
        headers=headers(),
        json={"decision": "answer", "value": "Yes", "storage_scope": "global", "expected_version": interrupt["version"]},
    )
    assert rejected.status_code == 409
