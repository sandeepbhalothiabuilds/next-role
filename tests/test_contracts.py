import pytest
from pydantic import ValidationError

from packages.domain.schemas import (
    FillAction,
    InterruptDecision,
    ProfileFactCreate,
    TargetFingerprint,
)


def test_contracts_reject_unknown_keys():
    with pytest.raises(ValidationError):
        ProfileFactCreate(key="contact.email", label="Email", value="a@example.test", surprise=True)


def test_fill_action_cannot_contain_arbitrary_code_action():
    with pytest.raises(ValidationError):
        FillAction(field_id="x", action_type="execute_javascript", target=TargetFingerprint(role="text", accessible_name="Name"), value="alert(1)", evidence_ids=["ev_1"], confidence=.9, expected_page_fingerprint="page-1234")


def test_interrupt_answer_requires_value():
    with pytest.raises(ValidationError):
        InterruptDecision(decision="answer", expected_version=1)
