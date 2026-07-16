from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from packages.domain.schemas import (
    ApprovedAnswerCreate, FactDecision, FillAction, InterruptDecision, JobCreate, ProfileFactCreate,
    QueueCreate, ResolvePageRequest, ResultsRequest, SessionCreate, ProfileFactUpdate, new_id,
)

from .db import (
    AnswerRow, ApplicationSessionRow, AuditRow, DocumentRow, FactRow, FillPlanRow,
    IdempotencyRow, InterruptRow, JobRow, QueueRow, SessionLocal, UserRow, audit, get_db,
    init_db, now,
)
from .services import classify, coerce_for_control, current_matches, is_opaque_control_name, origin_of, rehash_plan, resolve_page, score_job, sensitive_fact_key
from .resume_parser import ResumeParseError, extract_resume_text, propose_resume_facts, proposals_from_ai_profile
from .model_gateway import GatewayError, gateway


ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "apps" / "web"
ARTIFACT_ROOT = Path(os.getenv("NEXTROLE_ARTIFACT_ROOT", str(ROOT / "data" / "artifacts")))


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
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_origin_regex=r"chrome-extension://[a-p]{32}", allow_credentials=False, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Content-Type", "X-User-ID", "Idempotency-Key", "If-Match"])


def current_user(x_user_id: Annotated[str | None, Header()] = None) -> str:
    if os.getenv("NEXTROLE_FAKE_AUTH", "true").lower() != "true" and not x_user_id:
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


def interrupt_json(row: InterruptRow) -> dict:
    return {"id": row.id, "session_id": row.session_id, "field_id": row.field_id, "type": row.kind, "question": row.question, "reason": row.reason, "options": row.options, "status": row.status, "version": row.version, "value": row.value}


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    correlation = request.headers.get("x-correlation-id") or f"c_{uuid4().hex}"
    message = exc.detail if isinstance(exc.detail, str) else "Request failed"
    return JSONResponse(status_code=exc.status_code, content={"error": {"code": f"HTTP_{exc.status_code}", "message": message, "correlationId": correlation, "retryable": exc.status_code >= 500, "details": exc.detail if isinstance(exc.detail, dict) else {}}})


@app.get("/v1/health/live")
def live():
    return {"status": "ok", "service": "nextrole-pilot", "version": app.version}


@app.get("/v1/health/ready")
def ready(db: DB):
    db.execute(select(UserRow.id).limit(1))
    return {"status": "ready", "database": "ok", "model_mode": f"mistral:{gateway.model}" if gateway.enabled else "deterministic-fallback"}


@app.get("/v1/me")
def me(db: DB, user_id: User):
    user = db.get(UserRow, user_id)
    if not user:
        raise HTTPException(401, "Unknown local user")
    return {"id": user.id, "display_name": user.display_name, "profile_version": user.profile_version, "policy_version": user.policy_version, "features": ["ai_resume_parsing", "semantic_question_resolution", "profile", "autofill_copilot", "matching", "supervised_queue"], "model": {"enabled": gateway.enabled, "provider": "mistral" if gateway.enabled else None, "name": gateway.model if gateway.enabled else None}, "environment": os.getenv("NEXTROLE_ENV", "development")}


@app.get("/v1/profile")
def get_profile(response: Response, db: DB, user_id: User):
    user = db.get(UserRow, user_id)
    if not user:
        raise HTTPException(404, "Profile not found")
    facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id).order_by(FactRow.key)))
    response.headers["ETag"] = f'W/"{user.profile_version}"'
    return {"version": user.profile_version, "facts": [fact_json(f) for f in facts]}


def replace_fact(db: Session, user_id: str, source: FactRow, value: str, label: str | None = None, sensitivity: str | None = None) -> FactRow:
    """Create an immutable, candidate-approved version and retire the old active value."""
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
    user = db.get(UserRow, user_id); user.profile_version += 1
    audit(db, user_id, "fact.edited", "profile_fact", row.id, key=row.key, version=row.version)
    db.commit()
    return fact_json(row)


@app.post("/v1/profile/facts/{fact_id}:restore")
def restore_fact(fact_id: str, db: DB, user_id: User):
    source = owned(db, FactRow, fact_id, user_id)
    row = replace_fact(db, user_id, source, source.value, source.label, source.sensitivity)
    user = db.get(UserRow, user_id); user.profile_version += 1
    audit(db, user_id, "fact.restored", "profile_fact", row.id, key=row.key, restored_from=source.version)
    db.commit()
    return fact_json(row)


@app.post("/v1/profile/setup")
def save_profile_setup(items: list[ProfileFactCreate], db: DB, user_id: User):
    if len(items) > 50:
        raise HTTPException(422, "Too many profile fields")
    saved = []
    for item in items:
        current = db.scalar(select(FactRow).where(FactRow.user_id == user_id, FactRow.key == item.key).order_by(FactRow.version.desc(), FactRow.created_at.desc()).limit(1))
        if current:
            row = replace_fact(db, user_id, current, item.value, item.label, item.sensitivity.value)
        else:
            row = FactRow(id=new_id("fact"), user_id=user_id, key=item.key, label=item.label, value=item.value, sensitivity=item.sensitivity.value, status="approved", approved_at=now(), evidence=[{"id": new_id("ev"), "source_type": "candidate", "source_id": user_id, "label": "Candidate completed profile setup", "verified": True}])
            db.add(row)
        saved.append(row)
    user = db.get(UserRow, user_id); user.profile_version += 1
    audit(db, user_id, "profile.setup_saved", "profile", user_id, fields=len(saved))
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
    for row in proposed:
        prior = approved_by_key.get(row.key)
        if prior and prior.id != row.id:
            prior.status = "rejected"
            prior.version += 1
        row.status = "approved"
        row.version += 1
        row.approved_at = now()
        approved_by_key[row.key] = row
        if row.key == "identity.full_name":
            user.display_name = row.value
    user.profile_version += 1
    latest_document = db.scalar(select(DocumentRow).where(DocumentRow.user_id == user_id).order_by(DocumentRow.created_at.desc()).limit(1))
    if latest_document:
        latest_document.approved = True
        latest_document.status = "approved"
    audit(db, user_id, "facts.bulk_approved", "profile", user_id, count=len(proposed))
    db.commit()
    return {"approved": len(proposed), "profile_version": user.profile_version}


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


class DocumentCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=300)
    media_type: str = Field(pattern=r"^(text/plain|application/pdf|application/vnd.openxmlformats-officedocument.wordprocessingml.document)$")
    extracted_text: str = Field(default="", max_length=500_000)


@app.post("/v1/documents/uploads", status_code=201)
def upload_document(body: DocumentCreate, db: DB, user_id: User):
    row = DocumentRow(id=new_id("doc"), user_id=user_id, filename=body.filename, media_type=body.media_type, content=body.extracted_text, status="ready_for_review", approved=False)
    db.add(row); audit(db, user_id, "document.ingested", "document", row.id, filename=row.filename, bytes=len(row.content)); db.commit()
    return {"id": row.id, "filename": row.filename, "status": row.status, "approved": row.approved, "warning": "Extracted text is never silently promoted to approved facts."}


@app.get("/v1/documents")
def list_documents(db: DB, user_id: User):
    rows = db.scalars(select(DocumentRow).where(DocumentRow.user_id == user_id).order_by(DocumentRow.created_at.desc()))
    return [{"id": row.id, "filename": row.filename, "media_type": row.media_type, "status": row.status, "approved": row.approved, "character_count": len(row.content), "created_at": row.created_at} for row in rows]


@app.post("/v1/documents/upload-file", status_code=201)
async def upload_resume_file(file: Annotated[UploadFile, File()], db: DB, user_id: User):
    filename = Path(file.filename or "resume").name
    content_type = file.content_type or "application/octet-stream"
    try:
        data = await file.read(10 * 1024 * 1024 + 1)
        text = extract_resume_text(filename, content_type, data)
    except ResumeParseError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        await file.close()

    # Remove only the bundled fictional seed facts when the candidate supplies a real resume.
    existing_facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id)))
    for existing in existing_facts:
        if any("demo" in str(item.get("label", "")).lower() for item in (existing.evidence or [])):
            db.delete(existing)
        elif existing.key in {"experience.summary", "education.summary"} and any(item.get("source_type") == "document" for item in (existing.evidence or [])):
            db.delete(existing)
        elif existing.status == "proposed" and any(item.get("source_type") == "document" for item in (existing.evidence or [])):
            db.delete(existing)
    user = db.get(UserRow, user_id)
    if user and user.display_name == "Jordan Rivera":
        user.display_name = "Candidate"

    document = DocumentRow(id=new_id("doc"), user_id=user_id, filename=filename, media_type=content_type, content=text, status="ready_for_review", approved=False)
    artifact_directory = ARTIFACT_ROOT / user_id / document.id
    artifact_directory.mkdir(parents=True, exist_ok=True)
    (artifact_directory / filename).write_bytes(data)
    db.add(document)
    parser_mode = "deterministic-local"
    follow_up_questions: list[str] = []
    model_warning = None
    if gateway.enabled:
        try:
            ai_profile = await gateway.parse_resume(text)
            proposals = proposals_from_ai_profile(ai_profile)
            follow_up_questions = ai_profile.follow_up_questions
            parser_mode = f"mistral:{gateway.model}"
        except GatewayError as exc:
            proposals = propose_resume_facts(text)
            model_warning = str(exc)
    else:
        proposals = propose_resume_facts(text)
    created_facts = []
    for proposal in proposals:
        fact_id = new_id("fact")
        evidence = [{"id": new_id("ev"), "source_type": "document", "source_id": document.id, "label": f"Extracted from {filename}", "excerpt": proposal["value"][:500], "verified": True}]
        fact = FactRow(id=fact_id, user_id=user_id, key=proposal["key"], label=proposal["label"], value=proposal["value"], sensitivity="standard", status="proposed", evidence=evidence)
        db.add(fact)
        created_facts.append({"id": fact.id, "key": fact.key, "label": fact.label, "value": fact.value, "status": fact.status})
    audit(db, user_id, "document.parsed", "document", document.id, filename=filename, characters=len(text), proposed_facts=len(created_facts), parser=parser_mode, model_warning=bool(model_warning))
    db.commit()
    return {"id": document.id, "filename": filename, "status": document.status, "character_count": len(text), "proposed_facts": created_facts, "follow_up_questions": follow_up_questions, "parser": {"mode": parser_mode, "llm_used": parser_mode.startswith("mistral:")}, "model_warning": model_warning, "warning": "Review and approve the proposed facts before they can be used for autofill."}


@app.get("/v1/documents/{document_id}/status")
def document_status(document_id: str, db: DB, user_id: User):
    row = owned(db, DocumentRow, document_id, user_id)
    return {"id": row.id, "filename": row.filename, "media_type": row.media_type, "status": row.status, "approved": row.approved, "character_count": len(row.content)}


@app.get("/v1/documents/{document_id}/content")
def document_content(document_id: str, db: DB, user_id: User):
    row = owned(db, DocumentRow, document_id, user_id)
    if not row.approved:
        raise HTTPException(403, "Approve the resume before attaching it to applications")
    path = ARTIFACT_ROOT / user_id / row.id / Path(row.filename).name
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
async def resolve(session_id: str, body: ResolvePageRequest, db: DB, user_id: User, idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8)]):
    prior = db.scalar(select(IdempotencyRow).where(IdempotencyRow.user_id == user_id, IdempotencyRow.key == idempotency_key))
    if prior:
        return prior.response
    session = owned(db, ApplicationSessionRow, session_id, user_id)
    if body.page.origin.rstrip("/") != session.origin.rstrip("/") or origin_of(body.page.url) != session.origin.rstrip("/"):
        raise HTTPException(409, "Page origin does not match the bound session")
    if body.page.adapter in {x.strip() for x in os.getenv("NEXTROLE_ADAPTER_KILL_SWITCHES", "").split(",") if x.strip()}:
        raise HTTPException(423, "Adapter is disabled by kill switch; use manual mode")
    plan, interrupts = resolve_page(db, user_id, session_id, body, int(os.getenv("NEXTROLE_PLAN_TTL_SECONDS", "120")))
    model_warning = None
    reusable_sensitive = {"work_authorization", "sponsorship", "demographic", "export_control", "background", "compensation"}
    ai_candidates = [item for item in interrupts if item.type in {"missing_fact", "option_ambiguity"} or (item.type == "sensitive_answer" and any(f"as {category}" in item.reason for category in reusable_sensitive))]
    if gateway.enabled and ai_candidates:
        facts = list(db.scalars(select(FactRow).where(FactRow.user_id == user_id, FactRow.status == "approved")))
        approved_answers = [answer for answer in db.scalars(select(AnswerRow).where(AnswerRow.user_id == user_id, AnswerRow.status == "approved")) if not is_opaque_control_name(answer.question_pattern)]
        evidence = [{"key": fact.key, "label": fact.label, "value": fact.value} for fact in facts]
        evidence.extend({"key": f"answer.{answer.id}", "label": answer.question_pattern, "value": answer.value} for answer in approved_answers)
        fields_by_id = {field.field_id: field for field in body.fields}
        questions = [{"field_id": item.field_id, "question": item.question, "control": fields_by_id[item.field_id].control, "options": [option.model_dump(mode="json") for option in fields_by_id[item.field_id].options]} for item in ai_candidates]
        try:
            batch = await gateway.resolve_questions(questions, evidence)
            fact_by_key = {fact.key: fact for fact in facts}
            evidence_meta = {fact.key: {"id": fact.id, "sensitivity": fact.sensitivity, "candidate_declared": any(ev.get("source_type") == "candidate" for ev in (fact.evidence or []))} for fact in facts}
            evidence_meta.update({f"answer.{answer.id}": {"id": answer.id, "sensitivity": answer.sensitivity, "candidate_declared": True} for answer in approved_answers})
            resolved_ids: set[str] = set()
            interrupt_by_field = {item.field_id: item for item in ai_candidates}
            for decision in batch.decisions:
                field = fields_by_id.get(decision.field_id)
                cited = [evidence_meta[key] for key in decision.evidence_keys if key in evidence_meta]
                if decision.status != "answered" or decision.value is None or decision.confidence < 0.75 or not cited or not field:
                    continue
                interrupt = interrupt_by_field.get(decision.field_id)
                if interrupt and interrupt.type == "sensitive_answer":
                    candidate_declared = all(item["candidate_declared"] for item in cited)
                    if not candidate_declared:
                        continue
                raw_value = decision.value if isinstance(decision.value, str) else ", ".join(map(str, decision.value)) if isinstance(decision.value, list) else "true" if decision.value is True else "false"
                value = coerce_for_control(raw_value, field)
                if value is None:
                    continue
                if not current_matches(field, value):
                    plan.actions.append(FillAction(field_id=field.field_id, action_type={"text":"set_text","textarea":"set_text","select":"select_option","radio":"select_radio","checkbox":"toggle_checkbox","date":"set_date","combobox":"choose_combobox_option","multiselect":"add_multiselect_items","file":"attach_file","contenteditable":"set_contenteditable"}[field.control], target=field.target, value=value, evidence_ids=[item["id"] for item in cited], confidence=decision.confidence, requires_review=False, expected_page_fingerprint=body.page.page_fingerprint))
                resolved_ids.add(field.field_id)
            if resolved_ids:
                interrupts = [item for item in interrupts if item.field_id not in resolved_ids]
                rehash_plan(plan)
        except GatewayError as exc:
            model_warning = str(exc)
    session.page_fingerprint = body.page.page_fingerprint; session.manifest = body.model_dump(mode="json"); session.updated_at = now()
    for item in interrupts:
        db.add(InterruptRow(id=item.id, session_id=session_id, user_id=user_id, field_id=item.field_id, kind=item.type, question=item.question, reason=item.reason, options=[o.model_dump(mode="json") for o in item.options]))
    db.add(FillPlanRow(id=plan.id, session_id=session_id, user_id=user_id, origin=plan.origin, page_fingerprint=plan.page_fingerprint, plan_hash=plan.plan_hash, payload=plan.model_dump(mode="json"), expires_at=plan.expires_at))
    session.status = "awaiting_user" if interrupts else "ready_to_fill"
    response = {"session_id": session.id, "status": session.status, "fill_plan": plan.model_dump(mode="json"), "interrupts": [i.model_dump(mode="json") for i in interrupts], "model": {"enabled": gateway.enabled, "provider": "mistral" if gateway.enabled else None, "model": gateway.model if gateway.enabled else None, "warning": model_warning}}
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
def plan_results(plan_id: str, body: ResultsRequest, db: DB, user_id: User):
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
    failures = [r for r in body.results if r.status != "filled"]
    session = owned(db, ApplicationSessionRow, plan.session_id, user_id); session.status = "needs_rescan" if failures else "completed"
    response = {"session_id": session.id, "status": session.status, "filled": len(body.results) - len(failures), "issues": len(failures), "final_submission": "candidate_controlled"}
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


@app.post("/v1/exports")
def export_data(db: DB, user_id: User):
    facts = [fact_json(x) for x in db.scalars(select(FactRow).where(FactRow.user_id == user_id))]
    answers = [{"id": x.id, "intent": x.intent, "value": x.value, "scope": x.scope, "status": x.status} for x in db.scalars(select(AnswerRow).where(AnswerRow.user_id == user_id))]
    return {"export_version": "1.0", "generated_at": now(), "user_id": user_id, "profile_facts": facts, "approved_answers": answers}


@app.post("/v1/deletion-requests")
def delete_data(db: DB, user_id: User):
    for model in (FactRow, AnswerRow, DocumentRow, FillPlanRow, InterruptRow, ApplicationSessionRow, QueueRow, AuditRow, IdempotencyRow):
        db.execute(delete(model).where(model.user_id == user_id))
    db.execute(delete(UserRow).where(UserRow.id == user_id)); db.commit()
    return {"status": "deleted", "user_id": user_id, "backup_expiry_tracking": "production-only"}


app.mount("/assets", StaticFiles(directory=WEB), name="assets")


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(WEB / "index.html")
