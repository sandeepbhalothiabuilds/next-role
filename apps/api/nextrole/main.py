from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import stat
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from packages.agents import (
    ApplicationResolutionWorkflow,
    CandidateProfileIntakeAgent,
    CandidateProfilePersistenceAgent,
    ValidationRecoveryAgent,
)
from packages.agents.trace import TraceRecorder, new_trace_id
from packages.agents.validation import FillPlanAgent, PlanCriticAgent
from packages.domain.resume_attributes import catalog_for_prompt
from packages.domain.schemas import (
    ApprovedAnswerCreate,
    ApprovedAnswerUpdate,
    FactDecision,
    FillPlan,
    InterruptDecision,
    JobCreate,
    ProfileFactCreate,
    ProfileFactUpdate,
    QueueCreate,
    ResolvePageRequest,
    ResultsRequest,
    SessionCreate,
    new_id,
)

from .auth import (
    hash_password,
    issue_token,
    normalize_username,
    valid_username,
    verify_password,
    verify_token,
)
from .db import (
    AnswerRow,
    ApplicationSessionRow,
    AuditRow,
    CandidateProfileSnapshotRow,
    DocumentRow,
    FactRow,
    FillPlanRow,
    IdempotencyRow,
    InterruptRow,
    JobRow,
    QueueRow,
    SessionLocal,
    TraceSpanRow,
    UserRow,
    audit,
    get_db,
    init_db,
    now,
)
from .model_gateway import GatewayError, gateway
from .resume_parser import (
    RESUME_PIPELINE_VERSION,
    ResumeParseError,
    ScannedDocumentError,
    extract_resume_text,
)
from .services import classify, is_opaque_control_name, origin_of, score_job, sensitive_fact_key

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "apps" / "web"
ARTIFACT_ROOT = Path(os.getenv("NEXTROLE_ARTIFACT_ROOT", str(ROOT / "data" / "artifacts")))
profile_intake_agent = CandidateProfileIntakeAgent(gateway)
profile_persistence_agent = CandidateProfilePersistenceAgent()
application_workflow = ApplicationResolutionWorkflow(gateway)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db(seed=os.getenv("NEXTROLE_SEED_DEMO", "false").lower() == "true")
    with SessionLocal() as db:
        # Remove the short-lived employer-specific preference introduced in 0.5.
        # Employer checks now use the complete structured work-history declaration.
        db.execute(delete(FactRow).where(FactRow.key == "employment.snowflake"))
        if db.scalar(select(DocumentRow.id).where(DocumentRow.user_id == "demo-user").limit(1)):
            for fact in db.scalars(select(FactRow).where(FactRow.user_id == "demo-user")):
                if any("demo" in str(item.get("label", "")).lower() for item in (fact.evidence or [])):
                    db.delete(fact)
            user = db.get(UserRow, "demo-user")
            if user and user.display_name == "Jordan Rivera":
                user.display_name = "Candidate"
            db.commit()
    yield


app = FastAPI(
    title="NextRole Pilot API",
    version="0.1.0",
    description="Evidence-grounded application copilot. Local development profile.",
    lifespan=lifespan,
)
origins = [item.strip() for item in os.getenv("NEXTROLE_ALLOWED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(",") if item.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_origin_regex=r"chrome-extension://[a-p]{32}", allow_credentials=False, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type", "X-User-ID", "Idempotency-Key", "If-Match", "X-Correlation-ID", "X-Trace-ID"], expose_headers=["ETag", "X-Correlation-ID"])


@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    trace_id = new_trace_id(request.headers.get("x-correlation-id") or request.headers.get("x-trace-id"))
    request.state.trace_id = trace_id
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = trace_id
    return response


def current_user(
    db: Session = Depends(get_db),
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    x_user_id: Annotated[str | None, Header()] = None,
) -> str:
    """Resolve a real bearer session, with the header workspace only in dev.

    ``X-User-ID`` intentionally remains available in fake-auth mode because it
    makes local workspace switching and deterministic tests convenient. It is
    ignored entirely when fake auth is disabled.
    """
    fake_auth = os.getenv("NEXTROLE_FAKE_AUTH", "true").lower() == "true"
    token = authorization.removeprefix("Bearer ").strip() if authorization else None
    if token:
        try:
            token_user = verify_token(token)
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        if token_user and db.get(UserRow, token_user):
            return token_user
    if not fake_auth:
        raise HTTPException(status_code=401, detail="Authentication required")
    return x_user_id or "demo-user"


DB = Annotated[Session, Depends(get_db)]
User = Annotated[str, Depends(current_user)]


def owned(db: Session, model, resource_id: str, user_id: str):
    row = db.get(model, resource_id)
    if row is None or getattr(row, "user_id", None) != user_id:
        raise HTTPException(status_code=404, detail="Resource not found")
    return row


def fact_json(row: FactRow) -> dict:
    return {"id": row.id, "user_id": row.user_id, "key": row.key, "label": row.label, "value": row.value, "sensitivity": row.sensitivity, "status": row.status, "version": row.version, "evidence": row.evidence, "freshness_expires_at": row.freshness_expires_at, "created_at": row.created_at, "approved_at": row.approved_at}


def document_source_ids(fact: FactRow) -> set[str]:
    return {
        str(item.get("source_id"))
        for item in (fact.evidence or [])
        if item.get("source_type") == "document" and item.get("source_id")
    }


def selected_snapshot(db: Session, user: UserRow) -> CandidateProfileSnapshotRow | None:
    if user.active_profile_snapshot_id:
        selected = db.get(CandidateProfileSnapshotRow, user.active_profile_snapshot_id)
        if selected and selected.user_id == user.id:
            return selected
    return db.scalars(
        select(CandidateProfileSnapshotRow)
        .where(CandidateProfileSnapshotRow.user_id == user.id)
        .order_by(CandidateProfileSnapshotRow.version.desc())
        .limit(1)
    ).first()


def profile_facts_for_snapshot(facts: list[FactRow], snapshot: CandidateProfileSnapshotRow | None) -> list[FactRow]:
    """Return global candidate facts plus facts belonging to the active resume."""
    if not snapshot:
        return facts
    selected_document = snapshot.document_id
    global_active_keys = {
        fact.key
        for fact in facts
        if fact.status in {"approved", "proposed"} and not document_source_ids(fact)
    }
    visible: list[FactRow] = []
    for fact in facts:
        sources = document_source_ids(fact)
        if not sources:
            visible.append(fact)
        elif selected_document in sources:
            # A candidate edit is global and wins over the selected resume's
            # original value for the same key.
            if fact.status in {"approved", "proposed"} and fact.key in global_active_keys:
                continue
            visible.append(fact)
    return visible


def activate_snapshot_facts(db: Session, user: UserRow, snapshot: CandidateProfileSnapshotRow) -> None:
    """Make one parsed resume the only document-backed source used by autofill."""
    facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user.id)))
    selected: dict[str, FactRow] = {}
    for fact in facts:
        sources = document_source_ids(fact)
        if not sources:
            continue
        if fact.status in {"approved", "proposed"}:
            fact.status = "rejected"
            fact.approved_at = None
        if snapshot.document_id in sources and (fact.key not in selected or fact.created_at > selected[fact.key].created_at):
            selected[fact.key] = fact
    for fact in selected.values():
        fact.status = "approved"
        fact.approved_at = now()


def activate_snapshot(db: Session, user: UserRow, snapshot: CandidateProfileSnapshotRow) -> None:
    activate_snapshot_facts(db, user, snapshot)
    user.active_profile_snapshot_id = snapshot.id
    user.profile_version += 1
    audit(db, user.id, "profile.version_selected", "profile_snapshot", snapshot.id, version=snapshot.version, document_id=snapshot.document_id)


def interrupt_json(row: InterruptRow) -> dict:
    return {"id": row.id, "session_id": row.session_id, "field_id": row.field_id, "type": row.kind, "question": row.question, "reason": row.reason, "options": row.options, "status": row.status, "version": row.version, "value": row.value}


def artifact_path(*parts: str) -> Path:
    """Resolve user-controlled artifact segments without permitting path escape."""
    root = ARTIFACT_ROOT.resolve()
    candidate = root.joinpath(*parts).resolve()
    if candidate != root and root not in candidate.parents:
        raise HTTPException(400, "Invalid artifact path")
    return candidate


def remove_user_artifacts(path: Path) -> tuple[bool, str | None]:
    """Best-effort cleanup for local/OneDrive files without hiding DB deletion.

    Windows sync clients can briefly hold an uploaded file open. The workspace
    must still disappear from the application when that happens; the caller
    receives a warning so cleanup can be retried after the lock is released.
    """
    if not path.exists():
        return True, None

    def onerror(function, target, _exc_info):
        try:
            os.chmod(target, stat.S_IWRITE)
        except OSError:
            pass
        function(target)

    last_error: OSError | None = None
    for attempt in range(3):
        try:
            shutil.rmtree(path, onerror=onerror)
            return True, None
        except OSError as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(0.2 * (attempt + 1))
    return False, f"Workspace data was deleted, but its uploaded file is still locked by Windows or OneDrive ({type(last_error).__name__}). Close the file/sync activity and retry cleanup."


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    correlation = getattr(request.state, "trace_id", None) or request.headers.get("x-correlation-id") or f"c_{uuid4().hex}"
    message = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return JSONResponse(status_code=exc.status_code, content={"error": {"code": f"HTTP_{exc.status_code}", "message": message, "correlationId": correlation, "retryable": exc.status_code >= 500, "details": exc.detail if isinstance(exc.detail, dict) else {}}})


@app.get("/v1/health/live")
def live():
    return {"status": "ok", "service": "nextrole-pilot", "version": app.version}


@app.get("/v1/health/ready")
def ready(db: DB):
    db.execute(select(UserRow.id).limit(1))
    return {"status": "ready", "database": "ok", "model_mode": f"{gateway.provider}:{gateway.model}" if gateway.enabled else "deterministic-fallback"}


@app.get("/v1/me")
def me(db: DB, user_id: User):
    user = db.get(UserRow, user_id)
    if not user:
        raise HTTPException(401, "Unknown local user")
    return {"id": user.id, "display_name": user.display_name, "profile_version": user.profile_version, "policy_version": user.policy_version, "features": ["ai_resume_parsing", "semantic_question_resolution", "profile", "autofill_copilot", "matching", "supervised_queue"], "model": {"enabled": gateway.enabled, "provider": gateway.provider, "name": gateway.model if gateway.enabled else None}, "environment": os.getenv("NEXTROLE_ENV", "development")}


@app.get("/v1/profile")
def get_profile(response: Response, db: DB, user_id: User):
    user = db.get(UserRow, user_id)
    if not user:
        raise HTTPException(404, "Profile not found")
    all_facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id).order_by(FactRow.key)))
    active_snapshot = selected_snapshot(db, user)
    facts = profile_facts_for_snapshot(all_facts, active_snapshot)
    active_document = db.get(DocumentRow, active_snapshot.document_id) if active_snapshot else None
    response.headers["ETag"] = f'W/"{user.profile_version}"'
    return {
        "version": user.profile_version,
        "facts": [fact_json(f) for f in facts],
        "extracted_profile": active_snapshot.data if active_snapshot else None,
        "extracted_profile_version": active_snapshot.version if active_snapshot else None,
        "extracted_profile_status": "approved" if active_document and active_document.approved else "proposed" if active_snapshot else None,
        "selected_profile": {
            "id": active_snapshot.id,
            "version": active_snapshot.version,
            "document_id": active_snapshot.document_id,
            "filename": active_document.filename if active_document else None,
        } if active_snapshot else None,
    }


@app.get("/v1/profile/versions")
def profile_versions(db: DB, user_id: User):
    user = db.get(UserRow, user_id)
    if not user:
        raise HTTPException(404, "Profile not found")
    selected = selected_snapshot(db, user)
    snapshots = db.scalars(
        select(CandidateProfileSnapshotRow)
        .where(CandidateProfileSnapshotRow.user_id == user_id)
        .order_by(CandidateProfileSnapshotRow.version.desc())
    )
    result = []
    for snapshot in snapshots:
        document = db.get(DocumentRow, snapshot.document_id)
        experiences = snapshot.data.get("experiences") or []
        lead_role = next((item.get("title") or item.get("role") for item in experiences if item.get("title") or item.get("role")), None)
        result.append({
            "id": snapshot.id,
            "version": snapshot.version,
            "document_id": snapshot.document_id,
            "filename": document.filename if document else "Resume profile",
            "label": f"Version {snapshot.version} · {document.filename if document else 'Resume profile'}",
            "lead_role": lead_role,
            "experience_count": len(experiences),
            "created_at": snapshot.created_at,
            "approved": bool(document and document.approved),
            "selected": bool(selected and selected.id == snapshot.id),
        })
    return result


@app.post("/v1/profile/versions/{version}/select")
def select_profile_version(version: int, db: DB, user_id: User):
    user = db.get(UserRow, user_id)
    if not user or version < 1:
        raise HTTPException(404, "Profile version not found")
    snapshot = db.scalar(
        select(CandidateProfileSnapshotRow)
        .where(CandidateProfileSnapshotRow.user_id == user_id, CandidateProfileSnapshotRow.version == version)
    )
    if not snapshot:
        raise HTTPException(404, "Profile version not found")
    if user.active_profile_snapshot_id == snapshot.id:
        # A previous upload/approval may have left this snapshot selected while
        # its document-backed facts were retired by another profile version.
        # Reconcile even on a same-version selection so the extension never
        # sees an apparently selected profile with missing contact fields.
        activate_snapshot_facts(db, user, snapshot)
        db.commit()
        return {"selected": True, "version": snapshot.version, "profile_version": user.profile_version, "no_change": True}
    activate_snapshot(db, user, snapshot)
    db.commit()
    return {"selected": True, "version": snapshot.version, "profile_version": user.profile_version, "no_change": False}


def replace_fact(db: Session, user_id: str, source: FactRow, value: str, label: str | None = None, sensitivity: str | None = None) -> FactRow:
    """Create an immutable, candidate-approved version and retire the old active value."""
    active = db.scalars(
        select(FactRow)
        .where(FactRow.user_id == user_id, FactRow.key == source.key, FactRow.status.in_(["approved", "proposed"]))
        .order_by(FactRow.version.desc(), FactRow.created_at.desc())
    ).first()
    if active and active.value.strip() == value.strip() and active.sensitivity == (sensitivity or active.sensitivity):
        if active.status == "proposed":
            active.status = "approved"
            active.approved_at = now()
        return active
    latest_version = db.scalar(select(FactRow.version).where(FactRow.user_id == user_id, FactRow.key == source.key).order_by(FactRow.version.desc()).limit(1)) or 0
    for active in db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.key == source.key, FactRow.status.in_(["approved", "proposed"]))):
        active.status = "rejected"
    row = FactRow(
        id=new_id("fact"), user_id=user_id, key=source.key, label=label or source.label,
        value=value, sensitivity=sensitivity or source.sensitivity, status="approved",
        version=latest_version + 1, approved_at=now(),
        evidence=[{"id": new_id("ev"), "source_type": "candidate", "source_id": source.id, "label": "Candidate edited profile value", "verified": True}],
    )
    db.add(row)
    return row


@app.post("/v1/profile/facts", status_code=201)
def create_fact(body: ProfileFactCreate, db: DB, user_id: User):
    user = db.get(UserRow, user_id)
    if not user:
        raise HTTPException(401, "Unknown user")
    row = FactRow(id=new_id("fact"), user_id=user_id, key=body.key, label=body.label, value=body.value, sensitivity=body.sensitivity.value, evidence=[e.model_dump(mode="json") for e in body.evidence], freshness_expires_at=body.freshness_expires_at)
    db.add(row); audit(db, user_id, "fact.proposed", "profile_fact", row.id, key=row.key); db.commit()
    return fact_json(row)


@app.put("/v1/profile/facts/{fact_id}")
def update_fact(fact_id: str, body: ProfileFactUpdate, db: DB, user_id: User):
    source = owned(db, FactRow, fact_id, user_id)
    row = replace_fact(db, user_id, source, body.value, body.label, body.sensitivity.value if body.sensitivity else None)
    user = db.get(UserRow, user_id)
    if row.id != source.id or row.status != source.status:
        user.profile_version += 1
        audit(db, user_id, "fact.edited", "profile_fact", row.id, key=row.key, version=row.version)
    db.commit()
    return fact_json(row)


@app.post("/v1/profile/facts/{fact_id}:restore")
def restore_fact(fact_id: str, db: DB, user_id: User):
    source = owned(db, FactRow, fact_id, user_id)
    row = replace_fact(db, user_id, source, source.value, source.label, source.sensitivity)
    user = db.get(UserRow, user_id)
    if row.id != source.id:
        user.profile_version += 1
        audit(db, user_id, "fact.restored", "profile_fact", row.id, key=row.key, restored_from=source.version)
    db.commit()
    return fact_json(row)


@app.delete("/v1/profile/facts/{fact_id}")
def delete_fact(fact_id: str, db: DB, user_id: User):
    """Retire a complete fact key while retaining its immutable history."""
    source = owned(db, FactRow, fact_id, user_id)
    rows = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.key == source.key, FactRow.status.in_(["approved", "proposed"]))))
    if not rows:
        raise HTTPException(404, "Profile field not found")
    for row in rows:
        row.status = "rejected"
        row.approved_at = None
    user = db.get(UserRow, user_id)
    user.profile_version += 1
    audit(db, user_id, "fact.deleted", "profile_fact", source.key, key=source.key, versions=len(rows))
    db.commit()
    return {"deleted": True, "key": source.key, "versions": len(rows), "profile_version": user.profile_version}


@app.delete("/v1/profile/records/{record_type}/{index}")
def delete_profile_record(record_type: str, index: int, db: DB, user_id: User):
    """Retire every active field in one repeatable profile record.

    History remains auditable, while approved consumers (including the browser
    extension) only see active facts. This avoids destructive deletion of the
    candidate's evidence history and makes record deletion survive reloads.
    """
    if record_type not in {"experience", "education", "certification"} or index < 1:
        raise HTTPException(422, "Unsupported profile record")
    prefix = f"{record_type}.{index}."
    rows = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.key.startswith(prefix), FactRow.status.in_(["approved", "proposed"]))))
    if not rows:
        raise HTTPException(404, "Profile record not found")
    for row in rows:
        row.status = "rejected"
        row.approved_at = None
    user = db.get(UserRow, user_id)
    user.profile_version += 1
    audit(db, user_id, "profile.record_deleted", "profile_record", f"{record_type}.{index}", record_type=record_type, index=index, fields=len(rows))
    db.commit()
    return {"deleted": True, "record_type": record_type, "index": index, "fields": len(rows), "profile_version": user.profile_version}


@app.post("/v1/profile/setup")
def save_profile_setup(items: list[ProfileFactCreate], db: DB, user_id: User):
    if len(items) > 50:
        raise HTTPException(422, "Too many profile fields")
    saved = []
    changed = False
    for item in items:
        current = db.scalar(select(FactRow).where(FactRow.user_id == user_id, FactRow.key == item.key).order_by(FactRow.version.desc(), FactRow.created_at.desc()).limit(1))
        if current:
            row = replace_fact(db, user_id, current, item.value, item.label, item.sensitivity.value)
            changed = changed or row.id != current.id or row.status != current.status
        else:
            row = FactRow(id=new_id("fact"), user_id=user_id, key=item.key, label=item.label, value=item.value, sensitivity=item.sensitivity.value, status="approved", approved_at=now(), evidence=[{"id": new_id("ev"), "source_type": "candidate", "source_id": user_id, "label": "Candidate completed profile setup", "verified": True}])
            db.add(row)
            changed = True
        saved.append(row)
    user = db.get(UserRow, user_id)
    if changed:
        user.profile_version += 1
    audit(db, user_id, "profile.setup_saved", "profile", user_id, fields=len(saved), changed=changed)
    db.commit()
    return {"saved": len(saved), "profile_version": user.profile_version}


@app.post("/v1/profile/facts/{fact_id}/approve")
def decide_fact(fact_id: str, body: FactDecision, db: DB, user_id: User):
    row = owned(db, FactRow, fact_id, user_id)
    if row.version != body.expected_version:
        raise HTTPException(409, "Fact version changed")
    if body.decision == "approve":
        previous = db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.key == row.key, FactRow.status == "approved", FactRow.id != row.id))
        for prior in previous:
            prior.status = "rejected"
            prior.version += 1
    row.status = "approved" if body.decision == "approve" else "rejected"
    row.version += 1; row.approved_at = now() if body.decision == "approve" else None
    user = db.get(UserRow, user_id); user.profile_version += 1
    if body.decision == "approve" and row.key == "identity.full_name":
        user.display_name = row.value
    audit(db, user_id, f"fact.{row.status}", "profile_fact", row.id, key=row.key); db.commit()
    return fact_json(row)


@app.post("/v1/profile/facts:approve-all")
def approve_all_facts(db: DB, user_id: User):
    proposed = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.status == "proposed").order_by(FactRow.created_at)))
    if not proposed:
        return {"approved": 0, "profile_version": db.get(UserRow, user_id).profile_version}
    approved_by_key = {fact.key: fact for fact in db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.status == "approved"))}
    user = db.get(UserRow, user_id)
    approved_count = 0
    unchanged_count = 0
    for row in proposed:
        prior = approved_by_key.get(row.key)
        if prior and prior.id != row.id and prior.value.strip() == row.value.strip():
            row.status = "rejected"
            row.approved_at = None
            row.version += 1
            unchanged_count += 1
            continue
        if prior and prior.id != row.id:
            prior.status = "rejected"
            prior.version += 1
        row.status = "approved"
        row.version += 1
        row.approved_at = now()
        approved_by_key[row.key] = row
        approved_count += 1
        if row.key == "identity.full_name":
            user.display_name = row.value
    user.profile_version += 1 if approved_count else 0
    latest_document = db.scalar(select(DocumentRow).where(DocumentRow.user_id == user_id).order_by(DocumentRow.created_at.desc()).limit(1))
    if latest_document:
        latest_document.approved = True
        latest_document.status = "approved"
    active_snapshot = selected_snapshot(db, user)
    if active_snapshot:
        # Reconcile the selected resume source after bulk approval. This also
        # repairs profiles created before the active-profile selector existed.
        activate_snapshot_facts(db, user, active_snapshot)
    audit(db, user_id, "facts.bulk_approved", "profile", user_id, count=approved_count, unchanged=unchanged_count)
    db.commit()
    return {"approved": approved_count, "unchanged": unchanged_count, "profile_version": user.profile_version}


@app.get("/v1/answers")
def list_answers(db: DB, user_id: User):
    rows = db.scalars(select(AnswerRow).where(AnswerRow.user_id == user_id).order_by(AnswerRow.created_at.desc()))
    return [{"id": r.id, "intent": r.intent, "question_pattern": r.question_pattern, "value": r.value, "scope": r.scope, "scope_value": r.scope_value, "sensitivity": r.sensitivity, "evidence_ids": r.evidence_ids, "status": r.status, "version": r.version, "created_at": r.created_at} for r in rows]


@app.post("/v1/answers", status_code=201)
def create_answer(body: ApprovedAnswerCreate, db: DB, user_id: User):
    existing = set(db.scalars(select(FactRow.id).where(FactRow.user_id == user_id)))
    if not set(body.evidence_ids).issubset(existing):
        raise HTTPException(422, "Every answer must cite candidate-owned evidence")
    row = AnswerRow(id=new_id("ans"), user_id=user_id, intent=body.intent, question_pattern=body.question_pattern, value=body.value, scope=body.scope, scope_value=body.scope_value, sensitivity=body.sensitivity.value, evidence_ids=body.evidence_ids, freshness_expires_at=body.freshness_expires_at, status="approved")
    db.add(row); audit(db, user_id, "answer.approved", "approved_answer", row.id, scope=row.scope); db.commit()
    return {"id": row.id, "status": row.status, "version": row.version}


@app.put("/v1/answers/{answer_id}")
def update_answer(answer_id: str, body: ApprovedAnswerUpdate, db: DB, user_id: User):
    row = owned(db, AnswerRow, answer_id, user_id)
    question = body.question_pattern.strip()
    value = body.value.strip()
    if row.question_pattern == question and row.value == value:
        return {"id": row.id, "question_pattern": row.question_pattern, "value": row.value, "status": row.status, "version": row.version}
    row.question_pattern = question
    row.value = value
    row.version += 1
    audit(db, user_id, "answer.edited", "approved_answer", row.id, scope=row.scope, version=row.version)
    db.commit()
    return {"id": row.id, "question_pattern": row.question_pattern, "value": row.value, "status": row.status, "version": row.version}


class DocumentCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=300)
    media_type: str = Field(pattern=r"^(text/plain|text/markdown|text/html|application/json|application/rtf|application/pdf|application/vnd.openxmlformats-officedocument.wordprocessingml.document)$")
    extracted_text: str = Field(default="", max_length=500_000)


class RegistrationRequest(BaseModel):
    display_name: str = Field(min_length=2, max_length=200)
    username: str | None = Field(default=None, min_length=3, max_length=120)
    password: str | None = Field(default=None, min_length=12, max_length=256)


class LoginRequest(BaseModel):
    username: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=1, max_length=256)


@app.post("/v1/auth/register", status_code=201)
def register(body: RegistrationRequest, db: DB):
    """Create a local workspace or a password-backed local account.

    Hosted deployments should normally use an OIDC gateway. Password-backed
    registration is provided for self-hosted/local deployments and never
    stores the clear-text password.
    """
    fake_auth = os.getenv("NEXTROLE_FAKE_AUTH", "true").lower() == "true"
    username = normalize_username(body.username) if body.username else None
    if not fake_auth and (not username or not body.password):
        raise HTTPException(422, "Username and password are required when fake auth is disabled")
    if username and not valid_username(username):
        raise HTTPException(422, "Username must use 3-120 lowercase letters, numbers, dots, underscores, or hyphens")
    if username and db.scalar(select(UserRow).where(UserRow.username == username)):
        raise HTTPException(409, "That username is already registered")
    user_id = new_id("user")
    try:
        password_hash = hash_password(body.password) if body.password else None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    row = UserRow(id=user_id, display_name=body.display_name.strip(), username=username, password_hash=password_hash, profile_version=1, policy_version=1)
    db.add(row)
    audit(db, user_id, "user.registered", "user", user_id, auth_mode="local")
    db.commit()
    token = None
    if password_hash:
        try:
            token = issue_token(row.id)
        except RuntimeError as exc:
            db.rollback()
            raise HTTPException(503, str(exc)) from exc
    return {"id": row.id, "display_name": row.display_name, "profile_version": row.profile_version, "access_token": token, "token_type": "bearer" if token else None, "next": "upload_profile"}


@app.post("/v1/auth/login")
def login(body: LoginRequest, db: DB):
    """Authenticate a local account and return a short-lived bearer session."""
    username = normalize_username(body.username)
    row = db.scalar(select(UserRow).where(UserRow.username == username))
    if not row or not verify_password(body.password, row.password_hash):
        raise HTTPException(401, "Invalid username or password")
    try:
        token = issue_token(row.id)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    audit(db, row.id, "user.logged_in", "user", row.id, auth_mode="local_password")
    db.commit()
    return {"id": row.id, "display_name": row.display_name, "profile_version": row.profile_version, "access_token": token, "token_type": "bearer", "expires_in": 60 * 60 * 12}


@app.post("/v1/auth/logout")
def logout():
    """Stateless bearer sessions are discarded by the client on logout."""
    return {"status": "signed_out"}


@app.get("/v1/auth/local-users")
def local_users(db: DB):
    """List local development workspaces so the dashboard can switch identities."""
    if os.getenv("NEXTROLE_FAKE_AUTH", "true").lower() != "true":
        raise HTTPException(404, "Local account switching is disabled; use the configured identity provider")
    return [{"id": row.id, "display_name": row.display_name} for row in db.scalars(select(UserRow).order_by(UserRow.created_at.desc()))]


@app.get("/v1/onboarding/status")
def onboarding_status(db: DB, user_id: User):
    user = db.get(UserRow, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id)))
    documents = list(db.scalars(select(DocumentRow).where(DocumentRow.user_id == user_id)))
    proposed = sum(1 for fact in facts if fact.status == "proposed")
    approved = sum(1 for fact in facts if fact.status == "approved")
    return {
        "registered": True,
        "profile_ready": approved > 0,
        "review_required": proposed > 0,
        "approved_fact_count": approved,
        "proposed_fact_count": proposed,
        "document_count": len(documents),
        "next": "review_profile" if proposed else "upload_profile" if not documents else "open_extension",
    }


@app.post("/v1/documents/uploads", status_code=201)
def upload_document(body: DocumentCreate, db: DB, user_id: User):
    content_hash = hashlib.sha256(body.extracted_text.encode("utf-8")).hexdigest()
    row = DocumentRow(id=new_id("doc"), user_id=user_id, filename=body.filename, media_type=body.media_type, content=body.extracted_text, content_hash=content_hash, status="ready_for_review", approved=False)
    db.add(row); audit(db, user_id, "document.ingested", "document", row.id, filename=row.filename, bytes=len(row.content)); db.commit()
    return {"id": row.id, "filename": row.filename, "status": row.status, "approved": row.approved, "warning": "Extracted text is never silently promoted to approved facts."}


@app.get("/v1/documents")
def list_documents(db: DB, user_id: User):
    rows = db.scalars(select(DocumentRow).where(DocumentRow.user_id == user_id).order_by(DocumentRow.created_at.desc()))
    return [{"id": row.id, "filename": row.filename, "media_type": row.media_type, "status": row.status, "approved": row.approved, "character_count": len(row.content), "created_at": row.created_at} for row in rows]


@app.post("/v1/documents/upload-file", status_code=201)
async def upload_resume_file(
    request: Request,
    file: Annotated[UploadFile, File()],
    db: DB,
    user_id: User,
):
    filename = Path(file.filename or "resume").name
    content_type = file.content_type or "application/octet-stream"
    ocr_used = False
    try:
        data = await file.read(10 * 1024 * 1024 + 1)
        # PDF/DOCX parsing is CPU-bound and legacy DOC parsing uses Word COM;
        # keep it off FastAPI's event loop so another workspace request can
        # still receive a health/status response while this upload runs.
        text = await asyncio.to_thread(extract_resume_text, filename, content_type, data)
    except ScannedDocumentError as exc:
        if not gateway.enabled:
            raise HTTPException(422, str(exc) + " Configure Mistral or OpenRouter OCR, or upload a text-based document.") from exc
        try:
            text = await gateway.ocr_document(data, content_type)
            ocr_used = True
        except GatewayError as ocr_error:
            raise HTTPException(422, "Scanned PDF OCR failed; upload a text-based resume or retry later.") from ocr_error
    except ResumeParseError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        await file.close()

    content_hash = hashlib.sha256(data).hexdigest()
    duplicate = db.scalars(
        select(DocumentRow)
        .where(DocumentRow.user_id == user_id, DocumentRow.content_hash == content_hash)
        .order_by(DocumentRow.created_at.desc())
        .limit(1)
    ).first()
    if duplicate:
        snapshot = db.scalars(
            select(CandidateProfileSnapshotRow)
            .where(CandidateProfileSnapshotRow.document_id == duplicate.id)
            .order_by(CandidateProfileSnapshotRow.version.desc())
            .limit(1)
        ).first()
        if snapshot and snapshot.data.get("pipeline_version") == RESUME_PIPELINE_VERSION:
            facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.status == "proposed")))
            response = {
            "id": duplicate.id,
            "filename": duplicate.filename,
            "status": duplicate.status,
            "character_count": len(duplicate.content),
            "profile_version": snapshot.version if snapshot else None,
            "profile_status": "approved" if duplicate.approved else "proposed" if snapshot else None,
            "ocr_used": False,
            "profile": snapshot.data if snapshot else None,
            "proposed_facts": [fact_json(fact) for fact in facts],
            "follow_up_questions": [],
            "parser": {"mode": "deduplicated", "llm_used": False, "agents": (snapshot.data.get("agent_steps", []) if snapshot else []), "catalog_size": (snapshot.data.get("catalog_size") if snapshot else None)},
            "model_warning": None,
            "no_change": True,
            "duplicate_of": duplicate.id,
            "warning": "This resume is unchanged; the existing profile version and review facts were reused.",
            }
            return response

    document = DocumentRow(id=new_id("doc"), user_id=user_id, filename=filename, media_type=content_type, content=text, content_hash=content_hash, status="ready_for_review", approved=False)
    artifact_directory = artifact_path(user_id, document.id)
    artifact_directory.mkdir(parents=True, exist_ok=True)
    (artifact_directory / filename).write_bytes(data)
    db.add(document)
    trace = TraceRecorder(db, user_id, request.state.trace_id, model=gateway.model if gateway.enabled else None)
    with trace.span("candidate_profile_intake", document_type=content_type, characters=len(text), ocr_used=ocr_used, catalog_fields=len(catalog_for_prompt())) as intake_trace:
        extraction = await profile_intake_agent.run(text)
        trace.model = extraction.parser_mode
        intake_trace["agent_chain"] = extraction.agent_chain
        intake_trace["validation_status"] = extraction.validation_report.get("status")
        intake_trace["validation_issue_count"] = len(extraction.validation_report.get("issues", []))
        intake_trace["model_repair_used"] = extraction.validation_report.get("model_repair_used", False)
        intake_trace["model_used"] = extraction.parser_mode not in {"deterministic-local", "unchanged"}
    with trace.span(profile_persistence_agent.name, proposals=len(extraction.proposals)):
        persisted = profile_persistence_agent.run(db, user_id, document, extraction)
    snapshot, created_facts = persisted.snapshot, persisted.proposed_facts
    if not persisted.unchanged:
        # Uploading a new resume creates the next selectable profile and makes
        # it the active candidate profile until the user chooses another one.
        user = db.get(UserRow, user_id)
        if user:
            user.active_profile_snapshot_id = snapshot.id
    # Remove only bundled seed facts and prior document proposals after the
    # new extraction is known to be a real change. A semantic no-op therefore
    # leaves the candidate's review state intact.
    if not persisted.unchanged:
        existing_facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id)))
        for existing in existing_facts:
            evidence = existing.evidence or []
            if any("demo" in str(item.get("label", "")).lower() for item in evidence):
                db.delete(existing)
            elif existing.key in {"experience.summary", "education.summary"} and any(item.get("source_type") == "document" for item in evidence):
                db.delete(existing)
            elif existing.status == "proposed" and any(item.get("source_type") == "document" and item.get("source_id") != document.id for item in evidence):
                db.delete(existing)
        user = db.get(UserRow, user_id)
        if user and user.display_name == "Jordan Rivera":
            user.display_name = "Candidate"
    audit(db, user_id, "document.parsed", "document", document.id, characters=len(text), proposed_facts=len(created_facts), parser=extraction.parser_mode, profile_version=snapshot.version, ocr_used=ocr_used, model_warning=bool(extraction.warning))
    response = {"id": document.id, "filename": filename, "status": document.status, "character_count": len(text), "profile_version": snapshot.version, "profile_status": "unchanged" if persisted.unchanged else "proposed", "ocr_used": ocr_used, "profile": snapshot.data if persisted.unchanged else extraction.profile, "proposed_facts": created_facts, "follow_up_questions": extraction.follow_up_questions, "parser": {"mode": "unchanged" if persisted.unchanged else extraction.parser_mode, "llm_used": extraction.parser_mode not in {"deterministic-local", "unchanged"}, "agents": extraction.agent_chain, "catalog_size": extraction.profile.get("catalog_size"), "validation": extraction.validation_report}, "model_warning": extraction.warning, "trace_id": trace.trace_id, "no_change": persisted.unchanged, "warning": "The existing profile version was reused because the structured resume data did not change." if persisted.unchanged else "Review and approve the proposed facts before they can be used for autofill."}
    db.commit()
    return response


@app.get("/v1/documents/{document_id}/status")
def document_status(document_id: str, db: DB, user_id: User):
    row = owned(db, DocumentRow, document_id, user_id)
    return {"id": row.id, "filename": row.filename, "media_type": row.media_type, "status": row.status, "approved": row.approved, "character_count": len(row.content)}


@app.get("/v1/documents/{document_id}/content")
def document_content(document_id: str, db: DB, user_id: User):
    row = owned(db, DocumentRow, document_id, user_id)
    if not row.approved:
        raise HTTPException(403, "Approve the resume before attaching it to applications")
    path = artifact_path(user_id, row.id, Path(row.filename).name)
    if not path.is_file():
        raise HTTPException(404, "The approved resume file must be uploaded again")
    return FileResponse(path, media_type=row.media_type, filename=row.filename)


@app.post("/v1/application-sessions", status_code=201)
def create_session(body: SessionCreate, db: DB, user_id: User, idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8)]):
    prior = db.scalar(select(IdempotencyRow).where(IdempotencyRow.user_id == user_id, IdempotencyRow.key == idempotency_key))
    if prior:
        return prior.response
    row = ApplicationSessionRow(id=new_id("sess"), user_id=user_id, origin=body.origin.rstrip("/"), job_title=body.job_title, employer=body.employer, external_job_id=body.external_job_id, status="initializing", created_at=now(), updated_at=now())
    response = {"id": row.id, "origin": row.origin, "status": row.status, "created_at": row.created_at.isoformat()}
    db.add(row); db.add(IdempotencyRow(id=new_id("idem"), user_id=user_id, key=idempotency_key, resource_type="application_session", resource_id=row.id, response=response)); audit(db, user_id, "session.created", "application_session", row.id, origin=row.origin); db.commit()
    return response


@app.post("/v1/application-sessions/{session_id}/pages:resolve")
async def resolve(request: Request, session_id: str, body: ResolvePageRequest, db: DB, user_id: User, idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8)]):
    prior = db.scalar(select(IdempotencyRow).where(IdempotencyRow.user_id == user_id, IdempotencyRow.key == idempotency_key))
    if prior:
        return prior.response
    session = owned(db, ApplicationSessionRow, session_id, user_id)
    if body.page.origin.rstrip("/") != session.origin.rstrip("/") or origin_of(body.page.url) != session.origin.rstrip("/"):
        raise HTTPException(409, "Page origin does not match the bound session")
    if body.page.adapter in {x.strip() for x in os.getenv("NEXTROLE_ADAPTER_KILL_SWITCHES", "").split(",") if x.strip()}:
        raise HTTPException(423, "Adapter is disabled by kill switch; use manual mode")
    analysis, mapping, trace = await application_workflow.run(db, user_id, session_id, body, request.state.trace_id, int(os.getenv("NEXTROLE_PLAN_TTL_SECONDS", "120")))
    plan, interrupts = mapping.plan, mapping.interrupts
    model_warning = mapping.warnings[0] if mapping.warnings else None
    session.page_fingerprint = body.page.page_fingerprint; session.manifest = body.model_dump(mode="json"); session.updated_at = now()
    for item in interrupts:
        db.add(InterruptRow(id=item.id, session_id=session_id, user_id=user_id, field_id=item.field_id, kind=item.type, question=item.question, reason=item.reason, options=[o.model_dump(mode="json") for o in item.options]))
    db.add(FillPlanRow(id=plan.id, session_id=session_id, user_id=user_id, origin=plan.origin, page_fingerprint=plan.page_fingerprint, plan_hash=plan.plan_hash, payload=plan.model_dump(mode="json"), expires_at=plan.expires_at))
    session.status = "awaiting_user" if interrupts else "ready_to_fill"
    response = {"session_id": session.id, "status": session.status, "fill_plan": plan.model_dump(mode="json"), "interrupts": [i.model_dump(mode="json") for i in interrupts], "analysis": {"agent": analysis.agent, "version": analysis.version, "source_language": analysis.source_language, "required_fields": analysis.required_fields, "unsupported_fields": analysis.unsupported_fields, "control_counts": analysis.control_counts, "reviewed_fields": [item.model_dump(mode="json") for item in analysis.reviewed_fields]}, "agent_chain": [analysis.agent, mapping.agent, PlanCriticAgent.name, FillPlanAgent.name], "trace_id": trace.trace_id, "model": {"enabled": gateway.enabled, "used": mapping.model_used, "provider": gateway.provider if mapping.model_used else None, "model": gateway.model if mapping.model_used else None, "warning": model_warning}}
    db.add(IdempotencyRow(id=new_id("idem"), user_id=user_id, key=idempotency_key, resource_type="page_resolution", resource_id=plan.id, response=response)); audit(db, user_id, "page.resolved", "application_session", session.id, actions=len(plan.actions), interrupts=len(interrupts), adapter=body.page.adapter); db.commit()
    return response


@app.get("/v1/application-sessions/{session_id}")
def get_session(session_id: str, db: DB, user_id: User):
    row = owned(db, ApplicationSessionRow, session_id, user_id)
    interrupts = list(db.scalars(select(InterruptRow).where(InterruptRow.session_id == row.id, InterruptRow.user_id == user_id)))
    return {"id": row.id, "origin": row.origin, "job_title": row.job_title, "employer": row.employer, "status": row.status, "page_fingerprint": row.page_fingerprint, "interrupts": [interrupt_json(i) for i in interrupts], "created_at": row.created_at}


@app.get("/v1/fill-plans/{plan_id}")
def get_plan(plan_id: str, db: DB, user_id: User):
    row = owned(db, FillPlanRow, plan_id, user_id)
    expires = row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at.tzinfo is None else row.expires_at
    if expires < datetime.now(timezone.utc):
        raise HTTPException(410, "Fill plan expired; rescan required")
    return row.payload


@app.post("/v1/fill-plans/{plan_id}/results")
def plan_results(request: Request, plan_id: str, body: ResultsRequest, db: DB, user_id: User):
    prior = db.scalar(select(IdempotencyRow).where(IdempotencyRow.user_id == user_id, IdempotencyRow.key == body.idempotency_key))
    if prior:
        return prior.response
    plan = owned(db, FillPlanRow, plan_id, user_id)
    if body.plan_hash != plan.plan_hash:
        raise HTTPException(409, "Plan hash mismatch")
    expires = plan.expires_at.replace(tzinfo=timezone.utc) if plan.expires_at.tzinfo is None else plan.expires_at
    if expires < datetime.now(timezone.utc):
        raise HTTPException(410, "Fill plan expired")
    if any(result.page_fingerprint != plan.page_fingerprint for result in body.results):
        raise HTTPException(409, "Page changed; rescan required")
    session = owned(db, ApplicationSessionRow, plan.session_id, user_id)
    trace = TraceRecorder(db, user_id, request.state.trace_id, session.id, gateway.model if gateway.enabled else None)
    with trace.span("validation_recovery", results=len(body.results), retry_count=session.recovery_attempts):
        outcome = ValidationRecoveryAgent.run(plan=FillPlan.model_validate(plan.payload), results=body.results, retry_count=session.recovery_attempts)
    if outcome.issues:
        session.recovery_attempts += 1
    session.status = outcome.session_status
    response = {"session_id": session.id, "status": session.status, "filled": outcome.filled, "issues": outcome.issues, "recovery": {"retry_allowed": outcome.retry_allowed, "failure_codes": outcome.failure_codes, "attempts": session.recovery_attempts}, "trace_id": trace.trace_id, "final_submission": "candidate_controlled"}
    failures = [r for r in body.results if r.status != "filled"]
    diagnostics = [{"field_id": item.field_id, "error_code": item.error_code, "validation_message": item.validation_message} for item in failures]
    db.add(IdempotencyRow(id=new_id("idem"), user_id=user_id, key=body.idempotency_key, resource_type="execution_results", resource_id=plan.id, response=response)); audit(db, user_id, "plan.results_ingested", "fill_plan", plan.id, filled=response["filled"], issues=response["issues"], failure_codes=diagnostics); db.commit()
    return response


@app.post("/v1/interrupts/{interrupt_id}:resume")
def resume_interrupt(interrupt_id: str, body: InterruptDecision, db: DB, user_id: User):
    row = owned(db, InterruptRow, interrupt_id, user_id)
    if row.version != body.expected_version or row.status != "open":
        raise HTTPException(409, "Interrupt already changed")
    if body.decision == "answer" and is_opaque_control_name(row.question):
        raise HTTPException(409, "The visible question was not recovered. Reload the current extension and rescan before answering; opaque ATS identifiers are never learned.")
    row.status = "resolved" if body.decision == "answer" else body.decision; row.value = body.value; row.version += 1
    if body.decision == "answer" and body.storage_scope != "one_time":
        semantic_intent, policy = classify(row.question)
        profile_key = sensitive_fact_key(policy, row.question) if row.kind == "sensitive_answer" else None
        option_label = next((item.get("label") for item in (row.options or []) if str(item.get("key")) == str(body.value)), None)
        stored_value = option_label or (body.value if isinstance(body.value, str) else "Yes" if body.value is True else "No" if body.value is False else ", ".join(map(str, body.value)) if isinstance(body.value, list) else json.dumps(body.value))
        if profile_key:
            current = db.scalar(select(FactRow).where(FactRow.user_id == user_id, FactRow.key == profile_key).order_by(FactRow.version.desc(), FactRow.created_at.desc()).limit(1))
            if current:
                replace_fact(db, user_id, current, stored_value, row.question[:160], "sensitive")
            else:
                db.add(FactRow(id=new_id("fact"), user_id=user_id, key=profile_key, label=row.question[:160], value=stored_value, sensitivity="sensitive", status="approved", approved_at=now(), evidence=[{"id": new_id("ev"), "source_type": "candidate", "source_id": row.id, "label": "Candidate answered application question", "verified": True}]))
            db.get(UserRow, user_id).profile_version += 1
        else:
            db.add(AnswerRow(id=new_id("ans"), user_id=user_id, intent=semantic_intent or f"custom.{row.field_id}", question_pattern=row.question, value=stored_value, scope=body.storage_scope, sensitivity="sensitive" if row.kind == "sensitive_answer" else "standard", evidence_ids=[row.id], status="approved"))
    remaining = db.scalar(select(InterruptRow).where(InterruptRow.session_id == row.session_id, InterruptRow.user_id == user_id, InterruptRow.status == "open").limit(1))
    session = owned(db, ApplicationSessionRow, row.session_id, user_id); session.status = "ready_to_fill" if not remaining else "awaiting_user"
    audit(db, user_id, "interrupt.resolved", "interrupt", row.id, decision=body.decision, scope=body.storage_scope); db.commit()
    return {"interrupt": interrupt_json(row), "session_status": session.status, "memory_update": "approved" if body.storage_scope != "one_time" else "not_stored"}


@app.get("/v1/jobs")
def jobs(db: DB, user_id: User, q: str | None = None):
    rows = list(db.scalars(select(JobRow).order_by(JobRow.created_at.desc())))
    if q:
        needle = q.lower(); rows = [r for r in rows if needle in f"{r.title} {r.employer} {r.description}".lower()]
    return [{"id": r.id, "title": r.title, "employer": r.employer, "location": r.location, "work_model": r.work_model, "description": r.description, "source_url": r.source_url, "source_approved": r.source_approved, "skills": r.skills, "freshness": r.freshness, "match": score_job(db, user_id, r)} for r in rows]


@app.post("/v1/jobs", status_code=201)
def add_job(body: JobCreate, db: DB, user_id: User):
    if not body.source_approved:
        raise HTTPException(422, "Only approved discovery sources may be ingested")
    row = JobRow(id=new_id("job"), **body.model_dump())
    db.add(row)
    try: db.commit()
    except IntegrityError:
        db.rollback(); raise HTTPException(409, "Job source URL already exists")
    return {"id": row.id, "match": score_job(db, user_id, row)}


@app.post("/v1/jobs/{job_id}:score")
def job_score(job_id: str, db: DB, user_id: User):
    job = db.get(JobRow, job_id)
    if not job: raise HTTPException(404, "Job not found")
    return score_job(db, user_id, job)


@app.get("/v1/application-queue")
def queue_list(db: DB, user_id: User):
    rows = db.scalars(select(QueueRow).where(QueueRow.user_id == user_id).order_by(QueueRow.created_at.desc()))
    return [{"id": r.id, "job_id": r.job_id, "status": r.status, "authorized": r.authorized, "preflight": r.preflight, "created_at": r.created_at} for r in rows]


@app.post("/v1/application-queue", status_code=201)
def queue_add(body: QueueCreate, db: DB, user_id: User):
    job = db.get(JobRow, body.job_id)
    if not job: raise HTTPException(404, "Job not found")
    assessment = score_job(db, user_id, job)
    if assessment["hard_disqualifiers"]: raise HTTPException(422, "Hard eligibility or source policy blocked this job")
    row = QueueRow(id=new_id("queue"), user_id=user_id, job_id=job.id, status="authorized_for_assist" if body.authorized else "saved", authorized=body.authorized, preflight={"match_score": assessment["score"], "final_submit": "blocked", "candidate_authorization": body.authorized})
    db.add(row)
    try: audit(db, user_id, "queue.created", "application_queue", row.id, authorized=body.authorized); db.commit()
    except IntegrityError: db.rollback(); raise HTTPException(409, "Job is already in your queue")
    return {"id": row.id, "status": row.status, "preflight": row.preflight}


@app.post("/v1/application-queue/{queue_id}:preflight")
def preflight(queue_id: str, db: DB, user_id: User):
    row = owned(db, QueueRow, queue_id, user_id); job = db.get(JobRow, row.job_id)
    reasons = []
    if not row.authorized: reasons.append("candidate_authorization_required")
    if not job.source_approved: reasons.append("source_not_approved")
    reasons.append("final_submission_requires_candidate")
    row.preflight = {"allowed_to_open_and_fill": row.authorized and job.source_approved, "allowed_to_submit": False, "reasons": reasons}; db.commit()
    return row.preflight


@app.get("/v1/audit")
def audit_log(db: DB, user_id: User, limit: int = 100):
    rows = db.scalars(select(AuditRow).where(AuditRow.user_id == user_id).order_by(AuditRow.created_at.desc()).limit(min(limit, 200)))
    return [{"id": r.id, "event_type": r.event_type, "resource_type": r.resource_type, "resource_id": r.resource_id, "metadata": r.metadata_json, "created_at": r.created_at} for r in rows]


@app.get("/v1/traces")
def trace_list(db: DB, user_id: User, limit: int = 8):
    """Return redacted, grouped agent runs for the dashboard observability view."""
    rows = list(db.scalars(
        select(TraceSpanRow)
        .where(TraceSpanRow.user_id == user_id)
        .order_by(TraceSpanRow.created_at.desc())
        .limit(min(max(limit, 1) * 12, 200))
    ))
    grouped = {}
    for row in rows:
        run = grouped.setdefault(row.trace_id, {
            "trace_id": row.trace_id,
            "session_id": row.session_id,
            "agents": [],
            "status": "completed",
            "duration_ms": 0,
            "model": row.model,
            "model_available": bool(row.model),
            "model_used": False,
            "created_at": row.created_at,
        })
        agent_chain = (row.metadata_json or {}).get("agent_chain")
        if isinstance(agent_chain, list) and agent_chain:
            run["agents"] = [*agent_chain, *[agent for agent in run["agents"] if agent not in agent_chain]]
        elif row.agent not in run["agents"]:
            # The query is newest-first for recent-run ordering; prepend each
            # node so the displayed chain remains execution order.
            run["agents"].insert(0, row.agent)
        run["duration_ms"] += row.duration_ms or 0
        run["model_used"] = run["model_used"] or bool((row.metadata_json or {}).get("model_used"))
        if row.status != "completed":
            run["status"] = row.status
        if row.created_at > run["created_at"]:
            run["created_at"] = row.created_at
    return list(grouped.values())[:min(max(limit, 1), 50)]


@app.get("/v1/traces/{trace_id}")
def trace_detail(trace_id: str, db: DB, user_id: User):
    """Return redacted node telemetry for one user-owned workflow transaction."""
    rows = list(db.scalars(select(TraceSpanRow).where(TraceSpanRow.trace_id == trace_id, TraceSpanRow.user_id == user_id).order_by(TraceSpanRow.created_at)))
    if not rows:
        raise HTTPException(404, "Trace not found")
    return {
        "trace_id": trace_id,
        "session_id": rows[0].session_id,
        "spans": [{"id": row.id, "agent": row.agent, "status": row.status, "duration_ms": row.duration_ms, "retry_count": row.retry_count, "model": row.model, "metadata": row.metadata_json, "created_at": row.created_at} for row in rows],
    }


@app.post("/v1/exports")
def export_data(db: DB, user_id: User):
    facts = [fact_json(x) for x in db.scalars(select(FactRow).where(FactRow.user_id == user_id))]
    answers = [{"id": x.id, "intent": x.intent, "value": x.value, "scope": x.scope, "status": x.status} for x in db.scalars(select(AnswerRow).where(AnswerRow.user_id == user_id))]
    profiles = [{"version": row.version, "document_id": row.document_id, "data": row.data, "created_at": row.created_at} for row in db.scalars(select(CandidateProfileSnapshotRow).where(CandidateProfileSnapshotRow.user_id == user_id).order_by(CandidateProfileSnapshotRow.version))]
    traces = [{"trace_id": row.trace_id, "session_id": row.session_id, "agent": row.agent, "status": row.status, "duration_ms": row.duration_ms, "metadata": row.metadata_json, "created_at": row.created_at} for row in db.scalars(select(TraceSpanRow).where(TraceSpanRow.user_id == user_id).order_by(TraceSpanRow.created_at))]
    return {"export_version": "1.0", "generated_at": now(), "user_id": user_id, "profile_facts": facts, "profile_snapshots": profiles, "approved_answers": answers, "traces": traces}


@app.post("/v1/deletion-requests")
def delete_data(db: DB, user_id: User):
    for model in (FactRow, AnswerRow, CandidateProfileSnapshotRow, DocumentRow, FillPlanRow, InterruptRow, ApplicationSessionRow, QueueRow, TraceSpanRow, AuditRow, IdempotencyRow):
        db.execute(delete(model).where(model.user_id == user_id))
    db.execute(delete(UserRow).where(UserRow.id == user_id)); db.commit()
    user_artifacts = artifact_path(user_id)
    artifacts_deleted, warning = remove_user_artifacts(user_artifacts)
    response = {"status": "deleted", "user_id": user_id, "artifacts_deleted": artifacts_deleted, "backup_expiry_tracking": "production-only"}
    if warning:
        response["warning"] = warning
    return response


app.mount("/assets", StaticFiles(directory=WEB), name="assets")


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(WEB / "index.html")
