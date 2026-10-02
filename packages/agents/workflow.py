from __future__ import annotations

from sqlalchemy.orm import Session

from packages.domain.schemas import ResolvePageRequest

from .answer_mapping import AnswerMappingAgent
from .contracts import AnswerMappingResult, PageAnalysisResult
from .page_analysis import ApplicationPageAnalysisAgent
from .registry import AgentRegistry
from .trace import TraceRecorder
from .validation import FillPlanAgent, PlanCriticAgent


class ApplicationResolutionWorkflow:
    """The local graph seam: analyze -> map -> validate plan.

    Each node is independently replaceable by a durable LangGraph node later;
    all state crossing the boundaries is already typed and traceable.
    """

    def __init__(self, model_gateway=None):
        self.page_agent = ApplicationPageAnalysisAgent()
        self.mapping_agent = (
            AnswerMappingAgent(model_gateway) if model_gateway is not None else AnswerMappingAgent()
        )
        self.registry = AgentRegistry()
        self.registry.register(self.page_agent)
        self.registry.register(self.mapping_agent)
        self.registry.register(PlanCriticAgent)
        self.registry.register(FillPlanAgent)

    async def run(
        self,
        db: Session,
        user_id: str,
        session_id: str,
        request: ResolvePageRequest,
        trace_id: str,
        ttl_seconds: int = 120,
    ) -> tuple[PageAnalysisResult, AnswerMappingResult, TraceRecorder]:
        trace = TraceRecorder(
            db,
            user_id,
            trace_id,
            session_id,
            self.mapping_agent.model_gateway.model
            if self.mapping_agent.model_gateway.enabled
            else None,
        )
        with trace.span(
            self.page_agent.name,
            fields=len(request.fields),
            required=sum(1 for field in request.fields if field.required),
        ):
            analysis = self.page_agent.run(request)
        normalized_request = request.model_copy(update={"fields": analysis.fields})
        with trace.span(
            self.mapping_agent.name, fields=len(analysis.fields), language=analysis.source_language
        ) as mapping_trace:
            mapping = await self.mapping_agent.run(
                db, user_id, session_id, normalized_request, ttl_seconds
            )
            mapping_trace["model_used"] = mapping.model_used
        with trace.span(
            PlanCriticAgent.name,
            actions=len(mapping.plan.actions),
            interrupts=len(mapping.interrupts),
        ):
            reviewed_plan, critic_warnings = PlanCriticAgent.review(mapping.plan, normalized_request.fields)
            if critic_warnings:
                mapping = mapping.model_copy(update={
                    "plan": reviewed_plan,
                    "warnings": [*mapping.warnings, *critic_warnings],
                })
        with trace.span(
            FillPlanAgent.name,
            actions=len(mapping.plan.actions),
            interrupts=len(mapping.interrupts),
        ):
            FillPlanAgent.validate(
                mapping.plan,
                normalized_request.page.origin,
                normalized_request.page.page_fingerprint,
            )
        return analysis, mapping, trace
