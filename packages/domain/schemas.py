from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Sensitivity(StrEnum):
    STANDARD = "standard"
    SENSITIVE = "sensitive"
    PROHIBITED = "prohibited"


class ApprovalStatus(StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"


class EvidenceRef(StrictModel):
    id: str = Field(default_factory=lambda: new_id("ev"))
    source_type: Literal["candidate", "document", "approved_answer", "calculation"]
    source_id: str
    label: str
    excerpt: str | None = None
    verified: bool = True


class ProfileFactCreate(StrictModel):
    key: str = Field(min_length=2, max_length=120, pattern=r"^[a-z0-9_.-]+$")
    value: str = Field(min_length=1, max_length=5000)
    label: str = Field(min_length=1, max_length=160)
    sensitivity: Sensitivity = Sensitivity.STANDARD
    freshness_expires_at: datetime | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ProfileFact(ProfileFactCreate):
    id: str
    user_id: str
    version: int
    status: ApprovalStatus
    created_at: datetime
    approved_at: datetime | None = None


class ProfileFactUpdate(StrictModel):
    value: str = Field(min_length=1, max_length=5000)
    label: str | None = Field(default=None, min_length=1, max_length=160)
    sensitivity: Sensitivity | None = None


class FactDecision(StrictModel):
    decision: Literal["approve", "reject"]
    expected_version: int


class ApprovedAnswerCreate(StrictModel):
    intent: str = Field(min_length=2, max_length=120)
    question_pattern: str = Field(min_length=2, max_length=500)
    value: str = Field(min_length=1, max_length=5000)
    scope: Literal["global", "employer", "question", "jurisdiction", "one_time"] = "global"
    scope_value: str | None = None
    sensitivity: Sensitivity = Sensitivity.STANDARD
    evidence_ids: list[str] = Field(min_length=1)
    freshness_expires_at: datetime | None = None


class ApprovedAnswerUpdate(StrictModel):
    question_pattern: str = Field(min_length=2, max_length=500)
    value: str = Field(min_length=1, max_length=5000)


class ApprovedAnswer(ApprovedAnswerCreate):
    id: str
    user_id: str
    version: int
    status: ApprovalStatus
    created_at: datetime


class TargetFingerprint(StrictModel):
    role: str
    accessible_name: str
    stable_id: str | None = None
    field_name: str | None = None
    section_path: list[str] = Field(default_factory=list)
    option_fingerprint: str | None = None


class FieldOption(StrictModel):
    key: str
    label: str
    disabled: bool = False


class ValidationSpec(StrictModel):
    pattern: str | None = None
    min: float | None = None
    max: float | None = None
    max_length: int | None = Field(default=None, ge=1)


ControlType = Literal["text", "textarea", "select", "radio", "checkbox", "combobox", "multiselect", "date", "file", "contenteditable"]


class FieldManifest(StrictModel):
    field_id: str
    control: ControlType
    accessible_name: str = Field(min_length=1, max_length=500)
    instructions: str | None = Field(default=None, max_length=2000)
    section_path: list[str] = Field(default_factory=list)
    required: bool = False
    current_value_summary: str | None = Field(default=None, max_length=200)
    options: list[FieldOption] = Field(default_factory=list, max_length=500)
    validation: ValidationSpec = Field(default_factory=ValidationSpec)
    target: TargetFingerprint
    frame_origin: str
    frame_supported: bool = True
    sensitivity_hint: str | None = None
    source_language: str | None = Field(default=None, max_length=20)


class PageManifest(StrictModel):
    origin: str = Field(pattern=r"^https?://")
    url: str = Field(pattern=r"^https?://")
    title: str = Field(max_length=500)
    page_fingerprint: str = Field(min_length=8, max_length=128)
    scan_nonce: str = Field(min_length=8, max_length=128)
    adapter: str = "generic"
    adapter_version: str = "1.0.0"
    extension_version: str = "0.1.0"
    job_title: str | None = None
    employer: str | None = None


class SessionCreate(StrictModel):
    origin: str = Field(pattern=r"^https?://")
    job_title: str | None = Field(default=None, max_length=300)
    employer: str | None = Field(default=None, max_length=300)
    external_job_id: str | None = Field(default=None, max_length=200)


class ResolvePageRequest(StrictModel):
    page: PageManifest
    fields: list[FieldManifest] = Field(min_length=1, max_length=250)


ActionType = Literal["set_text", "select_option", "toggle_checkbox", "select_radio", "set_date", "choose_combobox_option", "add_multiselect_items", "attach_file", "set_contenteditable"]


class FillAction(StrictModel):
    action_id: str = Field(default_factory=lambda: new_id("act"))
    field_id: str
    action_type: ActionType
    target: TargetFingerprint
    value: str | bool | list[str]
    evidence_ids: list[str] = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)
    requires_review: bool = False
    expected_page_fingerprint: str


class FillPlan(StrictModel):
    id: str = Field(default_factory=lambda: new_id("plan"))
    session_id: str
    origin: str
    page_fingerprint: str
    policy_version: int = 1
    profile_version: int
    schema_version: str = "1.0"
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    actions: list[FillAction]
    plan_hash: str


class Interrupt(StrictModel):
    id: str = Field(default_factory=lambda: new_id("int"))
    session_id: str
    field_id: str
    type: Literal["missing_fact", "conflicting_fact", "sensitive_answer", "narrative_review", "option_ambiguity", "document_choice", "unsupported_control", "final_action"]
    question: str
    reason: str
    options: list[FieldOption] = Field(default_factory=list)
    suggested_value: str | None = None
    suggestion_source: Literal["ai", "deterministic"] | None = None
    version: int = 1
    status: Literal["open", "resolved", "manual", "skipped"] = "open"


class InterruptDecision(StrictModel):
    decision: Literal["answer", "manual", "skip"]
    value: str | bool | list[str] | None = None
    storage_scope: Literal["one_time", "question", "employer", "global"] = "one_time"
    expected_version: int

    @model_validator(mode="after")
    def answer_needs_value(self):
        if self.decision == "answer" and self.value is None:
            raise ValueError("answer decision requires value")
        return self


class ActionResult(StrictModel):
    action_id: str
    field_id: str
    status: Literal["filled", "failed", "manual", "blocked"]
    read_back: str | bool | list[str] | None = None
    error_code: str | None = None
    validation_message: str | None = None
    page_fingerprint: str


class ResultsRequest(StrictModel):
    plan_hash: str
    idempotency_key: str = Field(min_length=8, max_length=200)
    results: list[ActionResult] = Field(max_length=250)


class JobCreate(StrictModel):
    title: str
    employer: str
    location: str
    work_model: Literal["remote", "hybrid", "onsite"]
    description: str
    source_url: str
    source_approved: bool = True
    skills: list[str] = Field(default_factory=list)
    min_years: int = Field(default=0, ge=0, le=50)
    requires_sponsorship: bool | None = None


class QueueCreate(StrictModel):
    job_id: str
    authorized: bool = False


class APIErrorDetail(StrictModel):
    code: str
    message: str
    correlation_id: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class APIError(StrictModel):
    error: APIErrorDetail
