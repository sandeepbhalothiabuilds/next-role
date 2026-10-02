from packages.agents.page_analysis import ApplicationPageAnalysisAgent
from packages.agents.registry import AgentRegistry
from packages.agents.validation import PlanCriticAgent, ValidationRecoveryAgent
from packages.domain.schemas import (
    ActionResult,
    FieldManifest,
    FillAction,
    FillPlan,
    PageManifest,
    ResolvePageRequest,
    TargetFingerprint,
)


def page_request():
    page = PageManifest(
        origin="https://example.test",
        url="https://example.test/apply",
        title="Solicitud",
        page_fingerprint="page-agent-123",
        scan_nonce="nonce-agent-123",
    )
    field = FieldManifest(
        field_id="nombre",
        control="text",
        accessible_name="  Nombre   completo ",
        required=True,
        target=TargetFingerprint(role="textbox", accessible_name="Nombre completo"),
        frame_origin="https://example.test",
    )
    return ResolvePageRequest(page=page, fields=[field])


def test_page_analysis_agent_normalizes_and_detects_language():
    result = ApplicationPageAnalysisAgent().run(page_request())
    assert result.agent == "application_page_analysis"
    assert result.source_language == "es"
    assert result.fields[0].accessible_name == "Nombre completo"
    assert result.required_fields == 1
    assert result.control_counts == {"text": 1}
    assert result.reviewed_fields[0].field_id == "nombre"
    assert result.reviewed_fields[0].review_reason.startswith("Ready for deterministic mapping")


def test_agent_registry_is_code_owned_and_rejects_duplicate_names():
    registry = AgentRegistry()
    agent = type("Agent", (), {"name": "test_agent"})()
    registry.register(agent)
    assert registry.get("test_agent") is agent
    try:
        registry.register(agent)
    except ValueError as error:
        assert "already registered" in str(error)
    else:
        raise AssertionError("duplicate agents must be rejected")


def test_validation_recovery_allows_only_one_bounded_retry():
    result = ActionResult(
        action_id="act_1",
        field_id="name",
        status="failed",
        error_code="EXT_READBACK_MISMATCH",
        page_fingerprint="page-agent-123",
    )
    plan = FillPlan(
        session_id="session-agent-123",
        origin="https://example.test",
        page_fingerprint="page-agent-123",
        profile_version=1,
        expires_at="2030-01-01T00:00:00Z",
        actions=[
            FillAction(
                action_id="act_1",
                field_id="name",
                action_type="set_text",
                target=TargetFingerprint(role="textbox", accessible_name="Name"),
                value="Jordan",
                evidence_ids=["ev_1"],
                confidence=1,
                expected_page_fingerprint="page-agent-123",
            )
        ],
        plan_hash="hash-agent-123",
    )
    first = ValidationRecoveryAgent.run(plan, [result], retry_count=0)
    second = ValidationRecoveryAgent.run(plan, [result], retry_count=1)
    assert first.session_status == "needs_rescan"
    assert first.retry_allowed is True
    assert second.retry_allowed is False
    assert first.failure_codes == ["EXT_READBACK_MISMATCH"]


def test_plan_critic_drops_unknown_and_duplicate_actions():
    field = page_request().fields[0]
    plan = FillPlan(
        session_id="session-critic-123",
        origin="https://example.test",
        page_fingerprint="page-agent-123",
        profile_version=1,
        expires_at="2030-01-01T00:00:00Z",
        actions=[
            FillAction(action_id="act_low", field_id="nombre", action_type="set_text", target=field.target, value="A", evidence_ids=["ev_1"], confidence=.8, expected_page_fingerprint="page-agent-123"),
            FillAction(action_id="act_high", field_id="nombre", action_type="set_text", target=field.target, value="B", evidence_ids=["ev_2"], confidence=.95, expected_page_fingerprint="page-agent-123"),
            FillAction(action_id="act_unknown", field_id="other", action_type="set_text", target=field.target, value="C", evidence_ids=["ev_3"], confidence=.99, expected_page_fingerprint="page-agent-123"),
        ],
        plan_hash="hash-critic-123",
    )
    reviewed, warnings = PlanCriticAgent.review(plan, [field])
    assert [action.action_id for action in reviewed.actions] == ["act_high"]
    assert len(warnings) == 2


def test_page_resolution_exposes_redacted_trace(client):
    body = {
        "page": {
            "origin": "http://example.test",
            "url": "http://example.test/apply",
            "title": "Apply",
            "page_fingerprint": "page-trace-123",
            "scan_nonce": "nonce-trace-123",
        },
        "fields": [
            {
                "field_id": "first",
                "control": "text",
                "accessible_name": "First name",
                "required": True,
                "target": {
                    "role": "textbox",
                    "accessible_name": "First name",
                    "stable_id": "first",
                },
                "frame_origin": "http://example.test",
                "frame_supported": True,
            }
        ],
    }
    session = client.post(
        "/v1/application-sessions",
        headers={"X-User-ID": "demo-user", "Idempotency-Key": "agent-session-001"},
        json={"origin": "http://example.test", "job_title": "Engineer"},
    ).json()
    response = client.post(
        f"/v1/application-sessions/{session['id']}/pages:resolve",
        headers={
            "X-User-ID": "demo-user",
            "Idempotency-Key": "agent-resolve-001",
            "X-Correlation-ID": "trace-test-001",
        },
        json=body,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["trace_id"] == "trace-test-001"
    assert [
        span["agent"]
        for span in client.get(
            "/v1/traces/trace-test-001", headers={"X-User-ID": "demo-user"}
        ).json()["spans"]
    ] == [
        "application_page_analysis",
        "answer_mapping",
        "plan_critic",
        "fill_plan",
    ]
    trace = client.get("/v1/traces/trace-test-001", headers={"X-User-ID": "demo-user"}).json()
    assert all("question" not in span["metadata"] for span in trace["spans"])
    runs = client.get("/v1/traces?limit=1", headers={"X-User-ID": "demo-user"})
    assert runs.status_code == 200
    assert runs.json()[0]["agents"] == [
        "application_page_analysis",
        "answer_mapping",
        "plan_critic",
        "fill_plan",
    ]
    assert runs.json()[0]["model_used"] is False
