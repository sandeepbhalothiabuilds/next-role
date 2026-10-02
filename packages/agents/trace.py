from __future__ import annotations

import re
import time
from contextlib import contextmanager
from typing import Any, Iterator

from apps.api.nextrole.db import TraceSpanRow, now
from packages.domain.schemas import new_id

SENSITIVE_KEYS = {
    "answer",
    "answers",
    "content",
    "html",
    "prompt",
    "question",
    "resume",
    "screenshot",
    "text",
    "value",
    "raw",
    "document",
    "secret",
    "token",
}


def new_trace_id(value: str | None = None) -> str:
    if value and re.fullmatch(r"[A-Za-z0-9_.:-]{8,120}", value):
        return value
    return new_id("trace")


def redact_metadata(value: Any, key: str | None = None) -> Any:
    """Keep traces useful while making accidental sensitive logging difficult."""
    normalized_key = key.lower() if key else ""
    if key and (
        normalized_key in SENSITIVE_KEYS
        or any(normalized_key.startswith(f"{item}_") for item in SENSITIVE_KEYS)
    ):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): redact_metadata(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_metadata(item) for item in value[:100]]
    if isinstance(value, (str, int, float, bool)) or value is None:
        if isinstance(value, str) and len(value) > 300:
            return value[:300] + "…"
        return value
    return str(value)[:300]


class TraceRecorder:
    def __init__(
        self,
        db,
        user_id: str,
        trace_id: str,
        session_id: str | None = None,
        model: str | None = None,
    ):
        self.db = db
        self.user_id = user_id
        self.trace_id = new_trace_id(trace_id)
        self.session_id = session_id
        self.model = model

    @contextmanager
    def span(self, agent: str, *, retry_count: int = 0, **metadata) -> Iterator[dict[str, Any]]:
        span_metadata = dict(metadata)
        started = time.perf_counter()
        status = "completed"
        try:
            yield span_metadata
        except Exception:
            status = "failed"
            raise
        finally:
            self.db.add(
                TraceSpanRow(
                    id=new_id("span"),
                    trace_id=self.trace_id,
                    user_id=self.user_id,
                    session_id=self.session_id,
                    agent=agent,
                    status=status,
                    duration_ms=round((time.perf_counter() - started) * 1000, 2),
                    retry_count=retry_count,
                    model=self.model,
                    metadata_json=redact_metadata(span_metadata),
                    created_at=now(),
                )
            )
