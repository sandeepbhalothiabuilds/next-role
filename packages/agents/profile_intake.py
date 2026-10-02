from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from apps.api.nextrole.model_gateway import GatewayError, MistralGateway, gateway
from apps.api.nextrole.resume_parser import (
    RESUME_PIPELINE_VERSION,
    complete_attribute_inventory,
    proposals_from_ai_profile,
    structured_resume_profile,
)
from packages.domain.resume_attributes import catalog_for_prompt

from .resume_validation import validate_and_repair_resume


@dataclass(frozen=True)
class ProfileIntakeResult:
    profile: dict[str, Any]
    proposals: list[dict[str, str]]
    follow_up_questions: list[str]
    parser_mode: str
    warning: str | None = None
    agent_steps: list[str] = field(default_factory=list)
    agent_chain: list[str] = field(default_factory=list)
    validation_report: dict[str, Any] = field(default_factory=dict)


class ResumeAttributeCatalogAgent:
    name = "resume_attribute_catalog"
    version = "1.0.0"

    def run(self) -> list[dict[str, Any]]:
        return catalog_for_prompt()


class ResumeExtractionAgent:
    name = "resume_extraction"
    version = "1.0.0"

    def __init__(self, model_gateway: MistralGateway) -> None:
        self.model_gateway = model_gateway

    async def run(self, resume_text: str):
        if not self.model_gateway.enabled:
            raise GatewayError("AI resume extraction is not configured")
        return await self.model_gateway.parse_resume(resume_text)


class ResumeProfileValidationAgent:
    name = "resume_profile_validation"
    version = "1.0.0"

    async def run(self, extracted, resume_text: str, model_gateway: MistralGateway):
        merged, report, validation_agents = await validate_and_repair_resume(
            extracted,
            resume_text,
            model_gateway,
        )
        return complete_attribute_inventory(merged, structured_resume_profile(resume_text)), report, validation_agents


class CandidateProfileIntakeAgent:
    """Extract a proposed, evidence-linked profile without approving candidate facts."""

    def __init__(self, model_gateway: MistralGateway = gateway) -> None:
        self.model_gateway = model_gateway
        self.catalog_agent = ResumeAttributeCatalogAgent()
        self.extraction_agent = ResumeExtractionAgent(model_gateway)
        self.validation_agent = ResumeProfileValidationAgent()

    async def run(self, resume_text: str) -> ProfileIntakeResult:
        catalog = self.catalog_agent.run()
        steps = [self.catalog_agent.name]
        try:
            extracted = await self.extraction_agent.run(resume_text)
            steps.append(self.extraction_agent.name)
            extracted, validation_report, validation_agents = await self.validation_agent.run(extracted, resume_text, self.model_gateway)
            steps.append(self.validation_agent.name)
            profile = extracted.model_dump(mode="json")
            profile["schema_version"] = "1.0"
            profile["pipeline_version"] = RESUME_PIPELINE_VERSION
            profile["catalog_size"] = len(catalog)
            profile["agent_steps"] = steps
            profile["agent_chain"] = [*steps, *validation_agents]
            profile["validation"] = validation_report.as_dict()
            return ProfileIntakeResult(
                profile=profile,
                proposals=proposals_from_ai_profile(extracted),
                follow_up_questions=extracted.follow_up_questions,
                parser_mode=f"{getattr(self.model_gateway, 'provider', 'mistral')}:{self.model_gateway.model}",
                agent_steps=steps,
                agent_chain=[*steps, *validation_agents],
                validation_report=validation_report.as_dict(),
            )
        except GatewayError as exc:
            return await self._fallback(resume_text, str(exc), steps)

    @staticmethod
    async def _fallback(resume_text: str, warning: str | None = None, prior_steps: list[str] | None = None) -> ProfileIntakeResult:
        steps = list(prior_steps or [])
        structured_profile = structured_resume_profile(resume_text)
        structured, validation_report, validation_agents = await validate_and_repair_resume(
            structured_profile,
            resume_text,
            None,
        )
        structured = complete_attribute_inventory(structured, structured_profile)
        if ResumeProfileValidationAgent.name not in steps:
            steps.append(ResumeProfileValidationAgent.name)
        # The fallback uses the same catalog-backed contract as the model path.
        # Keep the legacy heuristic helper available for compatibility, but do
        # not persist its aggregate experience.N / resume.summary keys.
        proposals = proposals_from_ai_profile(structured)
        profile = structured.model_dump(mode="json")
        profile = {
            **profile,
            "schema_version": "1.0",
            "pipeline_version": RESUME_PIPELINE_VERSION,
            "catalog_size": len(catalog_for_prompt()),
            "agent_steps": steps,
            "agent_chain": [*steps, *validation_agents],
            "validation": validation_report.as_dict(),
            "fields": {item["key"]: item["value"] for item in proposals},
        }
        return ProfileIntakeResult(
            profile=profile,
            proposals=proposals,
            follow_up_questions=[],
            parser_mode="deterministic-local",
            warning=warning,
            agent_steps=steps,
            agent_chain=[*steps, *validation_agents],
            validation_report=validation_report.as_dict(),
        )
