from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from packages.domain.schemas import FieldManifest, FillPlan, Interrupt, PageManifest


class AgentContract(BaseModel):
    """Common metadata returned by every workflow node.

    Agents are intentionally ordinary typed Python components.  A future durable
    graph runtime can checkpoint these contracts without coupling the domain to a
    particular orchestration vendor.
    """

    model_config = ConfigDict(extra="forbid")
    agent: str
    version: str = "1.0.0"
    status: Literal["completed", "awaiting_user", "needs_rescan", "failed"] = "completed"
    warnings: list[str] = Field(default_factory=list)


class FieldReview(BaseModel):
    field_id: str
    question: str
    control: str
    required: bool
    option_count: int = Field(ge=0)
    current_value_present: bool = False
    supported: bool = True
    review_reason: str


class PageAnalysisResult(AgentContract):
    page: PageManifest
    fields: list[FieldManifest]
    source_language: str
    required_fields: int = Field(ge=0)
    unsupported_fields: int = Field(ge=0)
    control_counts: dict[str, int] = Field(default_factory=dict)
    reviewed_fields: list[FieldReview] = Field(default_factory=list)


class AnswerMappingResult(AgentContract):
    plan: FillPlan
    interrupts: list[Interrupt] = Field(default_factory=list)
    model_used: bool = False
    model_name: str | None = None


class ValidationRecoveryResult(AgentContract):
    session_status: Literal["completed", "needs_rescan", "manual"]
    filled: int = Field(ge=0)
    issues: int = Field(ge=0)
    retry_allowed: bool = False
    failure_codes: list[str] = Field(default_factory=list)
