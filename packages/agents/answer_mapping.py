from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.nextrole.db import AnswerRow, ApplicationSessionRow, FactRow
from apps.api.nextrole.model_gateway import GatewayError, MistralGateway, gateway
from apps.api.nextrole.services import (
    coerce_for_control,
    current_matches,
    deterministic_narrative_draft,
    is_opaque_control_name,
    rehash_plan,
    resolve_page,
)
from packages.domain.schemas import FillAction, ResolvePageRequest

from .contracts import AnswerMappingResult


class AnswerMappingAgent:
    """Resolve approved candidate evidence to page fields.

    The deterministic resolver always runs first. The model is only a bounded
    semantic fallback for unresolved questions and must cite supplied evidence.
    """

    name = "answer_mapping"
    version = "1.0.0"

    def __init__(self, model_gateway: MistralGateway = gateway):
        self.model_gateway = model_gateway

    async def run(
        self,
        db: Session,
        user_id: str,
        session_id: str,
        request: ResolvePageRequest,
        ttl_seconds: int = 120,
    ) -> AnswerMappingResult:
        plan, interrupts = resolve_page(db, user_id, session_id, request, ttl_seconds)
        model_warning = None
        model_invoked = False
        session = db.get(ApplicationSessionRow, session_id)
        job_title = request.page.job_title or (session.job_title if session else None)
        employer = request.page.employer or (session.employer if session else None)
        narrative_candidates = [item for item in interrupts if item.type == "narrative_review"]
        if self.model_gateway.enabled or narrative_candidates:
            candidates = [
                item for item in interrupts
                if item.type in {"missing_fact", "option_ambiguity"}
                or (
                    item.type == "sensitive_answer"
                    and not any(term in item.reason.lower() for term in ("legal acknowledgement", "consent"))
                )
            ]
            if candidates or narrative_candidates:
                facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.status == "approved")))
                answers = [
                    answer for answer in db.scalars(select(AnswerRow).where(AnswerRow.user_id == user_id, AnswerRow.status == "approved"))
                    if not is_opaque_control_name(answer.question_pattern)
                ]
                evidence = [{"key": fact.key, "label": fact.label, "value": fact.value} for fact in facts]
                evidence.extend({"key": f"answer.{answer.id}", "label": answer.question_pattern, "value": answer.value} for answer in answers)
                evidence_meta = {
                    fact.key: {
                        "id": fact.id,
                        "candidate_declared": any(ev.get("source_type") == "candidate" for ev in (fact.evidence or [])),
                    }
                    for fact in facts
                }
                evidence_meta.update({f"answer.{answer.id}": {"id": answer.id, "candidate_declared": True} for answer in answers})
                fields_by_id = {field.field_id: field for field in request.fields}

                if candidates and self.model_gateway.enabled:
                    questions = [
                        {
                            "field_id": item.field_id,
                            "question": item.question,
                            "control": fields_by_id[item.field_id].control,
                            "options": [option.model_dump(mode="json") for option in fields_by_id[item.field_id].options],
                        }
                        for item in candidates if item.field_id in fields_by_id
                    ]
                    try:
                        model_invoked = True
                        batch = await self.model_gateway.resolve_questions(questions, evidence)
                        by_field = {item.field_id: item for item in candidates}
                        resolved_ids: set[str] = set()
                        for decision in batch.decisions:
                            field = fields_by_id.get(decision.field_id)
                            cited = [evidence_meta[key] for key in decision.evidence_keys if key in evidence_meta]
                            if decision.status != "answered" or decision.value is None or decision.confidence < 0.75 or not cited or not field:
                                continue
                            interrupt = by_field.get(decision.field_id)
                            if interrupt and interrupt.type == "sensitive_answer" and not all(item["candidate_declared"] for item in cited):
                                continue
                            raw = decision.value if isinstance(decision.value, str) else ", ".join(map(str, decision.value)) if isinstance(decision.value, list) else "true" if decision.value is True else "false"
                            value = coerce_for_control(raw, field)
                            if value is None:
                                continue
                            if not current_matches(field, value):
                                plan.actions.append(FillAction(
                                    field_id=field.field_id,
                                    action_type={"text": "set_text", "textarea": "set_text", "select": "select_option", "radio": "select_radio", "checkbox": "toggle_checkbox", "date": "set_date", "combobox": "choose_combobox_option", "multiselect": "add_multiselect_items", "file": "attach_file", "contenteditable": "set_contenteditable"}[field.control],
                                    target=field.target, value=value, evidence_ids=[item["id"] for item in cited],
                                    confidence=decision.confidence, requires_review=False,
                                    expected_page_fingerprint=request.page.page_fingerprint,
                                ))
                            resolved_ids.add(field.field_id)
                        if resolved_ids:
                            interrupts = [item for item in interrupts if item.field_id not in resolved_ids]
                            rehash_plan(plan)
                    except GatewayError as exc:
                        model_warning = str(exc)

                for interrupt in narrative_candidates:
                    suggested = None
                    if self.model_gateway.enabled:
                        try:
                            model_invoked = True
                            decision = await self.model_gateway.generate_narrative(
                                interrupt.question,
                                job_title,
                                employer,
                                evidence,
                            )
                            cited = [evidence_meta[key] for key in decision.evidence_keys if key in evidence_meta]
                            if decision.status == "answered" and isinstance(decision.value, str) and decision.value.strip() and decision.confidence >= 0.75 and cited:
                                suggested = (decision.value.strip(), "ai")
                        except GatewayError as exc:
                            model_warning = str(exc)
                    if suggested is None:
                        fallback = deterministic_narrative_draft(job_title, employer, facts)
                        if fallback:
                            suggested = (fallback[0], "deterministic")
                    if suggested:
                        updated = interrupt.model_copy(update={
                            "suggested_value": suggested[0],
                            "suggestion_source": suggested[1],
                            "reason": "AI drafted a grounded response from approved evidence. Review and edit it before filling." if suggested[1] == "ai" else "A grounded draft was prepared from approved evidence because the AI provider was unavailable. Review and edit it before filling.",
                        })
                        interrupts = [updated if item.field_id == interrupt.field_id else item for item in interrupts]
        return AnswerMappingResult(
            agent=self.name,
            version=self.version,
            status="awaiting_user" if interrupts else "completed",
            warnings=[model_warning] if model_warning else [],
            plan=plan,
            interrupts=interrupts,
            model_used=model_invoked,
            model_name=self.model_gateway.model if self.model_gateway.enabled else None,
        )
