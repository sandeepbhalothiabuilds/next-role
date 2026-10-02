from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Iterator

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from packages.domain.schemas import new_id


def now() -> datetime:
    return datetime.now(timezone.utc)


DATABASE_URL = os.getenv("NEXTROLE_DATABASE_URL", "sqlite:///./nextrole.db")
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class UserRow(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(200))
    username: Mapped[str | None] = mapped_column(String(120), unique=True, index=True, nullable=True)
    password_hash: Mapped[str | None] = mapped_column(String(300), nullable=True)
    profile_version: Mapped[int] = mapped_column(Integer, default=1)
    policy_version: Mapped[int] = mapped_column(Integer, default=1)
    active_profile_snapshot_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FactRow(Base):
    __tablename__ = "profile_facts"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    key: Mapped[str] = mapped_column(String(120), index=True)
    label: Mapped[str] = mapped_column(String(160))
    value: Mapped[str] = mapped_column(Text)
    sensitivity: Mapped[str] = mapped_column(String(30), default="standard")
    status: Mapped[str] = mapped_column(String(30), default="proposed")
    version: Mapped[int] = mapped_column(Integer, default=1)
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    freshness_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AnswerRow(Base):
    __tablename__ = "approved_answers"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    intent: Mapped[str] = mapped_column(String(120), index=True)
    question_pattern: Mapped[str] = mapped_column(String(500))
    value: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(String(30), default="global")
    scope_value: Mapped[str | None] = mapped_column(String(300))
    sensitivity: Mapped[str] = mapped_column(String(30), default="standard")
    evidence_ids: Mapped[list] = mapped_column(JSON, default=list)
    freshness_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="approved")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DocumentRow(Base):
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    media_type: Mapped[str] = mapped_column(String(100))
    content: Mapped[str] = mapped_column(Text, default="")
    content_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(30), default="ready_for_review")
    approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CandidateProfileSnapshotRow(Base):
    __tablename__ = "candidate_profile_snapshots"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    document_id: Mapped[str] = mapped_column(String(80), index=True)
    version: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ApplicationSessionRow(Base):
    __tablename__ = "application_sessions"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    origin: Mapped[str] = mapped_column(String(500))
    job_title: Mapped[str | None] = mapped_column(String(300))
    employer: Mapped[str | None] = mapped_column(String(300))
    external_job_id: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(40), default="initializing")
    page_fingerprint: Mapped[str | None] = mapped_column(String(128))
    manifest: Mapped[dict | None] = mapped_column(JSON)
    recovery_attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class FillPlanRow(Base):
    __tablename__ = "fill_plans"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(80), index=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    origin: Mapped[str] = mapped_column(String(500))
    page_fingerprint: Mapped[str] = mapped_column(String(128))
    plan_hash: Mapped[str] = mapped_column(String(128), unique=True)
    payload: Mapped[dict] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class InterruptRow(Base):
    __tablename__ = "interrupts"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(80), index=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    field_id: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(60))
    question: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    options: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(30), default="open")
    value: Mapped[object | None] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class JobRow(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    title: Mapped[str] = mapped_column(String(300), index=True)
    employer: Mapped[str] = mapped_column(String(300), index=True)
    location: Mapped[str] = mapped_column(String(300))
    work_model: Mapped[str] = mapped_column(String(30))
    description: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(String(1000), unique=True)
    source_approved: Mapped[bool] = mapped_column(Boolean, default=True)
    skills: Mapped[list] = mapped_column(JSON, default=list)
    min_years: Mapped[int] = mapped_column(Integer, default=0)
    requires_sponsorship: Mapped[bool | None] = mapped_column(Boolean)
    freshness: Mapped[str] = mapped_column(String(30), default="fresh")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class QueueRow(Base):
    __tablename__ = "application_queue"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_queue_user_job"),)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    job_id: Mapped[str] = mapped_column(String(80), index=True)
    status: Mapped[str] = mapped_column(String(40), default="saved")
    authorized: Mapped[bool] = mapped_column(Boolean, default=False)
    preflight: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TraceSpanRow(Base):
    """Redacted workflow telemetry, separate from the user-facing audit log."""

    __tablename__ = "trace_spans"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(120), index=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    session_id: Mapped[str | None] = mapped_column(String(80), index=True)
    agent: Mapped[str] = mapped_column(String(120), index=True)
    status: Mapped[str] = mapped_column(String(30))
    duration_ms: Mapped[float] = mapped_column(Float, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    model: Mapped[str | None] = mapped_column(String(160))
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditRow(Base):
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    event_type: Mapped[str] = mapped_column(String(120), index=True)
    resource_type: Mapped[str] = mapped_column(String(80))
    resource_id: Mapped[str] = mapped_column(String(80))
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class IdempotencyRow(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (UniqueConstraint("user_id", "key", name="uq_idem_user_key"),)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(120), index=True)
    key: Mapped[str] = mapped_column(String(200))
    resource_type: Mapped[str] = mapped_column(String(80))
    resource_id: Mapped[str] = mapped_column(String(80))
    response: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


def get_db() -> Iterator[Session]:
    with SessionLocal() as db:
        yield db


def audit(db: Session, user_id: str, event: str, resource_type: str, resource_id: str, **metadata):
    db.add(AuditRow(id=new_id("aud"), user_id=user_id, event_type=event, resource_type=resource_type, resource_id=resource_id, metadata_json=metadata))


def init_db(seed: bool = True) -> None:
    Base.metadata.create_all(engine)
    # The local profile historically used create_all rather than migrations.
    # Keep existing developer databases usable when a new workflow column is
    # introduced; production deployments should use Alembic migrations.
    if DATABASE_URL.startswith("sqlite"):
        user_columns = {item["name"] for item in inspect(engine).get_columns("users")}
        with engine.begin() as connection:
            if "username" not in user_columns:
                connection.execute(text("ALTER TABLE users ADD COLUMN username VARCHAR(120)"))
            if "password_hash" not in user_columns:
                connection.execute(text("ALTER TABLE users ADD COLUMN password_hash VARCHAR(300)"))
            if "active_profile_snapshot_id" not in user_columns:
                connection.execute(text("ALTER TABLE users ADD COLUMN active_profile_snapshot_id VARCHAR(80)"))
            connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username_unique ON users(username) WHERE username IS NOT NULL"))
        columns = {item["name"] for item in inspect(engine).get_columns("application_sessions")}
        if "recovery_attempts" not in columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE application_sessions ADD COLUMN recovery_attempts INTEGER DEFAULT 0"))
        document_columns = {item["name"] for item in inspect(engine).get_columns("documents")}
        if "content_hash" not in document_columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE documents ADD COLUMN content_hash VARCHAR(64)"))
    with SessionLocal() as db:
        if db.get(UserRow, "demo-user"):
            return
        db.add(UserRow(id="demo-user", display_name="Jordan Rivera" if seed else "Candidate"))
        if not seed:
            db.commit()
            return
        facts = [
            ("identity.first_name", "First name", "Jordan"),
            ("identity.last_name", "Last name", "Rivera"),
            ("identity.full_name", "Full name", "Jordan Rivera"),
            ("contact.email", "Email", "jordan.rivera@example.test"),
            ("contact.phone", "Phone", "+1 555 010 2040"),
            ("location.city", "City", "Boston"),
            ("links.linkedin", "LinkedIn", "https://www.linkedin.com/in/jordan-rivera-demo"),
            ("skills", "Approved skills", "Python, FastAPI, AWS, PostgreSQL, React, TypeScript"),
            ("experience.years", "Years of experience", "7"),
        ]
        for key, label, value in facts:
            fid = new_id("fact")
            db.add(FactRow(id=fid, user_id="demo-user", key=key, label=label, value=value, status="approved", approved_at=now(), evidence=[{"id": new_id("ev"), "source_type": "candidate", "source_id": fid, "label": "Candidate approved demo fact", "verified": True}]))
        jobs = [
            ("Senior Backend Engineer", "Northstar Labs", "Remote - US", "remote", ["Python", "FastAPI", "AWS", "PostgreSQL"], 5),
            ("Full Stack Engineer", "Juniper Systems", "Boston, MA", "hybrid", ["TypeScript", "React", "Python", "PostgreSQL"], 4),
            ("Platform Engineer", "Atlas Works", "New York, NY", "onsite", ["Go", "Kubernetes", "GCP"], 6),
        ]
        for i, (title, employer, location, model, skills, years) in enumerate(jobs, 1):
            db.add(JobRow(id=f"job_demo_{i}", title=title, employer=employer, location=location, work_model=model, description=f"Build reliable products using {', '.join(skills)}.", source_url=f"https://jobs.example.test/{i}", source_approved=True, skills=skills, min_years=years))
        db.commit()
