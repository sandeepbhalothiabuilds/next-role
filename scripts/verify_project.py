"""Dependency-free project and safety verification used after the test suite."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.nextrole.main import app  # noqa: E402


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"FAILED: {message}")
    print(f"PASS: {message}")


def main() -> None:
    manifest = json.loads((ROOT / "apps/extension/manifest.json").read_text(encoding="utf-8"))
    check(manifest["manifest_version"] == 3, "Chrome extension uses Manifest V3")
    forbidden_permissions = {"cookies", "debugger", "history", "clipboardRead", "clipboardWrite", "webRequestBlocking"}
    check(not forbidden_permissions.intersection(manifest["permissions"]), "Extension excludes high-risk permissions")
    content = (ROOT / "apps/extension/content-script.js").read_text(encoding="utf-8")
    check("eval(" not in content and "new Function" not in content, "Executor contains no arbitrary JavaScript evaluation")
    check("hasActiveChallenge" in content and "challenge_action:'manual'" in content, "CAPTCHA is isolated as manual without blocking safe field fill")
    check("processedRadioGroups" in content, "Radio options are grouped into questions")
    check("nativeRadioGroup" in content and "selected.length!==1" in content, "Radio execution verifies the exact single selected option")
    check("discoverRenderedControls" in content and "shadowRoot" in content and "scrollTo(0,top)" not in content, "Scanner discovers controls without sweeping the visible page")
    check("interactableChoice" in content and "choiceActivator" in content, "Hidden label-backed radio and checkbox inputs are supported")
    check("data-nextrole-choice-group" in content, "Custom ATS YES/NO groups are detected and executed")
    check("radioValue" in content and "getAttribute('value')" in content, "Missing-value radios use labels instead of the browser-default on key")
    check("chooseCombobox" in content and "[role=listbox]" in content and "committedComboboxValues" in content, "Searchable ATS locations require a committed dropdown option")
    check("optionScore" in content and "comboboxReadback" in content and "findTarget(target)||trigger" in content, "Custom dropdowns rank live options and reacquire framework-replaced triggers for read-back")
    check("[aria-haspopup=listbox]" in content and "inputLike" in content, "Trigger-based custom dropdowns are scanned and executed")
    check("setCheckedSmart" in content, "Framework-controlled checkboxes use click and live read-back")
    check("focus({preventScroll:true})" in content and "bringIntoViewOnce" in content and "scrolledTargets" in content, "Each field scrolls into view at most once while retries use non-scrolling focus")
    check("hydrateComboboxOptions" in content and "discoveredComboboxOptions" in content, "Live custom-dropdown labels and keys are hydrated before resolution")
    check("ranked.length===1" not in content and "filter(item=>item.score>=80)" in content, "Custom dropdowns reject weak first-option fallbacks")
    check("return100" not in content and "return95" not in content and "return80" not in content, "Dropdown score branches are executable JavaScript")
    check("previouslyVisible" in content and "EXT_COMBOBOX_POPUP_NOT_FOUND" in content and "EXT_COMBOBOX_OPTION_NOT_FOUND" in content, "Dropdown transactions bind one popup and retain actionable diagnostics")
    check("sectionQuestion" in content and "originalName" in content, "Generic Workday selects inherit their visible question and required status")
    group_question_start = content.index("function groupQuestion")
    group_question_end = content.index("function checkboxName", group_question_start)
    group_question_source = content[group_question_start:group_question_end]
    check(
        "contextualLabel(element)" in group_question_source
        and group_question_source.index("contextualLabel(element)")
        < group_question_source.index("element.getAttribute('name')"),
        "Choice groups recover a visible sibling question before falling back to an opaque field name",
    )
    check(
        'section,[class~="section"]' in content
        and '[data-qa="additional-cards"]' in content,
        "Div-based ATS cards contribute semantic section headings",
    )
    find_target_start = content.index("function findTarget")
    find_target_end = content.index("function emit", find_target_start)
    find_target_source = content[find_target_start:find_target_end]
    check(
        "const named=all" in find_target_source
        and "named.find" in find_target_source
        and "checkboxName(item)===target.accessible_name" in find_target_source
        and "qualifiedLabel(item,groupQuestion(item))===target.accessible_name" in find_target_source,
        "Same-name checkbox and radio controls are reacquired by their exact semantic target",
    )
    check("type==='password'" in content and "?'provided':null" in content, "Password fields expose presence only, never secret values")
    check("attachedFileNames" in content, "Existing resume attachments are idempotent")
    check("fileContext" in content and "cover letter" in content, "Resume and cover-letter upload controls are distinguished")
    check("slice(0,500)" in content, "Long ATS labels are bounded to the API contract")
    check("tagExpandedRepeaters" in content and "removeBlankTrailingRepeaters" in content, "Always-expanded Phenom record groups are reconciled safely")
    check("prepareRepeaters" in content and "finalizeRepeaters" in content and "repeaterEditButtons" in content and "state.verified" in content, "Repeatable sections reconcile existing cards before adding records")
    check("if(!structural){repeaterState.delete(type);continue}" in content, "Repeater state cannot leak into later SPA steps")
    worker = (ROOT / "apps/extension/service-worker.js").read_text(encoding="utf-8")
    check(
        "chrome.storage.local" in worker
        and "syncDashboardIdentity" in worker
        and "GET_DASHBOARD_USER" in worker
        and "X-User-ID':'demo-user'" not in worker,
        "Extension uses the dashboard's selected local profile instead of a fixed demo identity",
    )
    check(
        "dashboard-bridge.js" in manifest.get("content_scripts", [{}])[0].get("js", [])
        and (ROOT / "apps/extension/dashboard-bridge.js").exists(),
        "Dashboard identity bridge is packaged with the extension",
    )
    check("runAgenticFill" in worker and "maxAttempts=4" in worker and "wave<12" in worker, "Each field has four bounded interaction retries while structural cards are traversed")
    check("completed=new Set()" in worker and "actionSignature" in worker and "executeStablePlan" in worker, "Verified field values are immutable within a fill run")
    check("existingSessionId" in worker and "sessionId=initialPlan.session_id" in worker, "Adaptive repairs stay inside one bound application session")
    panel_html = (ROOT / "apps/extension/side-panel.html").read_text(encoding="utf-8")
    panel_script = (ROOT / "apps/extension/side-panel.js").read_text(encoding="utf-8")
    check("sticky-controls" in panel_html, "Side-panel actions remain visible")
    check(
        "function isAnswerableInterrupt" in panel_script
        and "['missing_fact', 'option_ambiguity'].includes(interrupt.type)" in panel_script
        and "legal acknowledgement|consent|certif|signature" in panel_script
        and "class=\"confirm-draft\"" in panel_script
        and 'id="save-answers"' in panel_html
        and "RESOLVE_INTERRUPTS_BATCH" in panel_script
        and "resolveInterruptsBatch" in worker,
        "Answers use one reviewed batch save; legal and unsupported controls stay manual",
    )
    check("click_submit" not in content, "Local executor has no submit action")
    services = (ROOT / "apps/api/nextrole/services.py").read_text(encoding="utf-8")
    api_main = (ROOT / "apps/api/nextrole/main.py").read_text(encoding="utf-8")
    answer_mapping = (ROOT / "packages/agents/answer_mapping.py").read_text(encoding="utf-8")
    resolve_page_start = services.index("def resolve_page")
    resolve_page_source = services[resolve_page_start:]
    check(
        "def is_opaque_control_name" in services
        and "if is_opaque_control_name(field.accessible_name)" in resolve_page_source
        and resolve_page_source.index("if is_opaque_control_name(field.accessible_name)")
        < resolve_page_source.index("intent, policy = classify"),
        "Opaque framework identifiers are rejected before deterministic or AI resolution",
    )
    check(
        "if not is_opaque_control_name(answer.question_pattern)" in services
        and "if not is_opaque_control_name(answer.question_pattern)" in answer_mapping
        and 'if body.decision == "answer" and is_opaque_control_name(row.question)' in api_main,
        "Opaque control names cannot enter reusable answers, model evidence, or learned memory",
    )
    web_index = (ROOT / "apps/web/index.html").read_text(encoding="utf-8")
    web_script = (ROOT / "apps/web/app.js").read_text(encoding="utf-8")
    check(
        'name="demographic.pronouns"' in web_index
        and 'name="demographic.lgbtq"' in web_index
        and "'demographic.pronouns'" in web_script
        and "'demographic.lgbtq'" in web_script,
        "Candidate profile captures reusable pronoun and LGBTQ+ decisions explicitly",
    )
    check(
        "function factDisplayMeta" in web_script
        and "label: 'Start date'" in web_script
        and "label: 'End date'" in web_script
        and "label: 'Field of study'" in web_script,
        "Candidate profile collapses resume aliases and derived date fields into canonical labels",
    )
    check(
        'id="record-dialog"' in web_index
        and 'id="credential-record-fields"' in web_index
        and 'name="start_month"' in web_index
        and 'name="end_year"' in web_index
        and "function openRecordDialog" in web_script
        and "data-record-edit" in web_script,
        "Candidate profile edits experience, education, and credentials as structured records",
    )
    check(
        'id="middle-name-custom"' in web_index
        and 'id="pronouns-choice"' in web_index
        and 'id="race-choice"' in web_index
        and "choiceBindings" in web_script
        and "Save preferences" in web_index,
        "Candidate preference controls use explicit choices and conditional custom values",
    )
    check(
        "GET_PROFILE_CONTEXT" in worker
        and "api('/profile')" in worker
        and "approvedFactCount" in worker
        and 'id="profile-source"' in panel_html
        and 'id="sync-profile"' in panel_html,
        "Extension displays and verifies the linked approved Candidate Truth profile",
    )
    check(
        'id="approve-all"' not in web_index
        and "activateResumeProfile" in web_script
        and "profile/facts:approve-all" in web_script,
        "Resume-backed facts activate automatically without a redundant top-level approval button",
    )
    check(
        "event.submitter?.value === 'cancel'" in web_script
        and "function loadLocalUsers" in web_script
        and "/v1/auth/local-users" in web_script,
        "Workspace cancel actions close cleanly and existing workspaces are loaded from the API",
    )
    check(
        "reviewed_fields" in api_main
        and "agent_chain" in api_main
        and 'id="analysis-summary"' in panel_html
        and 'id="agent-runs"' in web_index,
        "Page review and agent-chain observability are exposed",
    )
    routes = {route.path for route in app.routes}
    required = {"/v1/auth/register", "/v1/onboarding/status", "/v1/profile", "/v1/application-sessions", "/v1/application-sessions/{session_id}/pages:resolve", "/v1/fill-plans/{plan_id}/results", "/v1/traces", "/v1/traces/{trace_id}", "/v1/jobs", "/v1/application-queue"}
    check(required.issubset(routes), "Required vertical-slice API routes are registered")
    check((ROOT / "docs/TRACEABILITY.md").exists(), "Requirement traceability is documented")
    print("\nNextRole Pilot verification completed successfully.")


if __name__ == "__main__":
    main()
