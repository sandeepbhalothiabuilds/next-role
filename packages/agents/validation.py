from __future__ import annotations

from apps.api.nextrole.services import rehash_plan
from packages.domain.schemas import ActionResult, FieldManifest, FillPlan

from .contracts import ValidationRecoveryResult


class FillPlanAgent:
    name = "fill_plan"
    version = "1.0.0"

    @classmethod
    def validate(cls, plan: FillPlan, origin: str, page_fingerprint: str) -> FillPlan:
        if plan.origin.rstrip("/") != origin.rstrip("/"):
            raise ValueError("Fill plan origin is not bound to the requested origin")
        if plan.page_fingerprint != page_fingerprint:
            raise ValueError("Fill plan page fingerprint is stale")
        if any(
            action.expected_page_fingerprint != plan.page_fingerprint for action in plan.actions
        ):
            raise ValueError("Fill action target is not bound to the plan fingerprint")
        action_ids = [action.action_id for action in plan.actions]
        if len(action_ids) != len(set(action_ids)):
            raise ValueError("Fill plan contains duplicate action IDs")
        return plan


class PlanCriticAgent:
    """Run a bounded safety review over a generated plan before persistence.

    The critic is deliberately deterministic. A model may propose a semantic
    mapping, but it cannot decide to target an unknown field, create duplicate
    actions, or operate on an unlabeled control. A repair pass keeps the plan
    executable and reports every repair to the workflow trace.
    """

    name = "plan_critic"
    version = "1.0.0"

    @classmethod
    def review(cls, plan: FillPlan, fields: list[FieldManifest]) -> tuple[FillPlan, list[str]]:
        known_fields = {field.field_id for field in fields}
        kept = []
        by_field = {}
        warnings: list[str] = []
        for action in plan.actions:
            if action.field_id not in known_fields:
                warnings.append(f"Dropped action for unknown field {action.field_id}.")
                continue
            if not action.target.accessible_name.strip():
                warnings.append(f"Dropped action for unlabeled field {action.field_id}.")
                continue
            prior = by_field.get(action.field_id)
            if prior is None:
                by_field[action.field_id] = action
                kept.append(action)
                continue
            if action.confidence > prior.confidence:
                kept[kept.index(prior)] = action
                by_field[action.field_id] = action
            warnings.append(f"Collapsed duplicate actions for field {action.field_id}.")
        if len(kept) != len(plan.actions) or any(left.action_id != right.action_id for left, right in zip(kept, plan.actions)):
            plan = plan.model_copy(update={"actions": kept})
            rehash_plan(plan)
        return plan, warnings


class ValidationRecoveryAgent:
    name = "validation_recovery"
    version = "1.0.0"

    @classmethod
    def run(
        cls, plan: FillPlan, results: list[ActionResult], retry_count: int = 0
    ) -> ValidationRecoveryResult:
        expected = {action.action_id: action.field_id for action in plan.actions}
        seen: set[str] = set()
        failures = []
        filled = 0
        codes: list[str] = []
        for result in results:
            if result.action_id not in expected or expected[result.action_id] != result.field_id:
                codes.append("UNKNOWN_ACTION_RESULT")
                continue
            if result.action_id in seen:
                codes.append("DUPLICATE_ACTION_RESULT")
                continue
            seen.add(result.action_id)
            if result.status == "filled":
                filled += 1
            else:
                failures.append(result)
                if result.error_code:
                    codes.append(result.error_code)
        missing = set(expected) - seen
        if missing:
            codes.append("MISSING_ACTION_RESULT")
        issues = (
            len(failures)
            + len(missing)
            + sum(code in {"UNKNOWN_ACTION_RESULT", "DUPLICATE_ACTION_RESULT"} for code in codes)
        )
        return ValidationRecoveryResult(
            agent=cls.name,
            version=cls.version,
            status="completed" if not failures else "needs_rescan",
            session_status="completed" if not failures else "needs_rescan",
            filled=filled,
            issues=issues,
            retry_allowed=issues > 0 and retry_count < 1,
            failure_codes=codes,
            warnings=["Fresh scan required before a bounded retry."] if failures else [],
        )
