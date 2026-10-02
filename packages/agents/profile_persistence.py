from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from apps.api.nextrole.db import CandidateProfileSnapshotRow, DocumentRow, FactRow
from packages.domain.schemas import new_id

from .profile_intake import ProfileIntakeResult


@dataclass(frozen=True)
class ProfilePersistenceResult:
    snapshot: CandidateProfileSnapshotRow
    proposed_facts: list[dict[str, str]]
    unchanged: bool = False


class CandidateProfilePersistenceAgent:
    """Persist only proposed profile data and its document evidence."""

    name = "candidate_profile_persistence"
    version = "1.0.0"

    @staticmethod
    def _canonical(value: dict) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def run(
        self, db: Session, user_id: str, document: DocumentRow, extraction: ProfileIntakeResult
    ) -> ProfilePersistenceResult:
        latest = db.scalars(
            select(CandidateProfileSnapshotRow)
            .where(CandidateProfileSnapshotRow.user_id == user_id)
            .order_by(CandidateProfileSnapshotRow.version.desc())
            .limit(1)
        ).first()
        if latest and self._canonical(latest.data) == self._canonical(extraction.profile):
            # A re-upload or a model retry that produces the same structured
            # profile is not a new profile version. Keep the existing
            # evidence-linked facts for the candidate to review.
            document.status = "duplicate"
            return ProfilePersistenceResult(snapshot=latest, proposed_facts=[], unchanged=True)
        snapshot = CandidateProfileSnapshotRow(
            id=new_id("profile"),
            user_id=user_id,
            document_id=document.id,
            version=(latest.version + 1) if latest else 1,
            data=extraction.profile,
        )
        db.add(snapshot)
        proposed: list[dict[str, str]] = []
        for proposal in extraction.proposals:
            fact_id = new_id("fact")
            evidence = [
                {
                    "id": new_id("ev"),
                    "source_type": "document",
                    "source_id": document.id,
                    "label": f"Extracted from {document.filename}",
                    "excerpt": proposal["value"][:500],
                    "verified": True,
                }
            ]
            fact = FactRow(
                id=fact_id,
                user_id=user_id,
                key=proposal["key"],
                label=proposal["label"],
                value=proposal["value"],
                sensitivity="standard",
                status="proposed",
                evidence=evidence,
            )
            db.add(fact)
            proposed.append(
                {
                    "id": fact.id,
                    "key": fact.key,
                    "label": fact.label,
                    "value": fact.value,
                    "status": fact.status,
                }
            )
        return ProfilePersistenceResult(snapshot=snapshot, proposed_facts=proposed)
