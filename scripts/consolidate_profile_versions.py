"""Keep one current profile value per key and one current extracted snapshot.

This is intentionally explicit and conservative. It only operates on the
configured SQLite database, creates a backup before applying changes, removes
legacy aggregate resume keys produced by the old parser, and leaves uploaded
source documents/artifacts untouched.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from apps.api.nextrole.db import (
    AnswerRow,
    CandidateProfileSnapshotRow,
    FactRow,
    SessionLocal,
    UserRow,
)

LEGACY_AGGREGATE_KEYS = re.compile(r"^(?:experience|education)\.\d+$")


def _database_path() -> Path:
    url = os.getenv("NEXTROLE_DATABASE_URL", "sqlite:///./nextrole.db")
    if not url.startswith("sqlite:///") or url.startswith("sqlite:///:memory:"):
        raise SystemExit("Refusing to consolidate a non-file SQLite database")
    path = Path(url.removeprefix("sqlite:///"))
    if not path.is_absolute():
        path = Path.cwd() / path
    path = path.resolve()
    if path.name != "nextrole.db":
        raise SystemExit(f"Refusing unexpected database target: {path}")
    if not path.is_file():
        raise SystemExit(f"Database does not exist: {path}")
    return path


def _backup(path: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = path.with_name(f"{path.name}.pre-consolidation-{stamp}.bak")
    shutil.copy2(path, target)
    return target


def _created_sort(row):
    return (row.created_at or datetime.min.replace(tzinfo=timezone.utc), row.version, row.id)


def consolidate(apply: bool) -> dict[str, int | str]:
    path = _database_path()
    with SessionLocal() as db:
        users = list(db.scalars(select(UserRow)).all())
        facts = list(db.scalars(select(FactRow)).all())
        snapshots = list(db.scalars(select(CandidateProfileSnapshotRow)).all())
        answers = list(db.scalars(select(AnswerRow)).all())

        fact_groups: dict[tuple[str, str], list[FactRow]] = defaultdict(list)
        legacy_facts: list[FactRow] = []
        for row in facts:
            if LEGACY_AGGREGATE_KEYS.fullmatch(row.key) or row.key == "resume.summary":
                legacy_facts.append(row)
            else:
                fact_groups[(row.user_id, row.key)].append(row)

        fact_keep: list[FactRow] = []
        fact_delete = list(legacy_facts)
        for rows in fact_groups.values():
            active = [row for row in rows if row.status in {"approved", "proposed"}]
            if not active:
                fact_delete.extend(rows)
                continue
            keep = max(active, key=_created_sort)
            fact_keep.append(keep)
            fact_delete.extend(row for row in rows if row.id != keep.id)

        snapshot_groups: dict[str, list[CandidateProfileSnapshotRow]] = defaultdict(list)
        for row in snapshots:
            snapshot_groups[row.user_id].append(row)
        snapshot_keep: list[CandidateProfileSnapshotRow] = []
        snapshot_delete: list[CandidateProfileSnapshotRow] = []
        for rows in snapshot_groups.values():
            keep = max(rows, key=_created_sort)
            snapshot_keep.append(keep)
            snapshot_delete.extend(row for row in rows if row.id != keep.id)

        answer_groups: dict[tuple, list[AnswerRow]] = defaultdict(list)
        for row in answers:
            answer_groups[(row.user_id, row.intent, row.question_pattern, row.scope, row.scope_value)].append(row)
        answer_keep: list[AnswerRow] = []
        answer_delete: list[AnswerRow] = []
        for rows in answer_groups.values():
            active = [row for row in rows if row.status == "approved"]
            if not active:
                answer_delete.extend(rows)
                continue
            keep = max(active, key=_created_sort)
            answer_keep.append(keep)
            answer_delete.extend(row for row in rows if row.id != keep.id)

        result: dict[str, int | str] = {
            "users": len(users),
            "facts_before": len(facts),
            "facts_removed": len(fact_delete),
            "snapshots_before": len(snapshots),
            "snapshots_removed": len(snapshot_delete),
            "answers_before": len(answers),
            "answers_removed": len(answer_delete),
            "fact_rows_kept": len(fact_keep),
            "snapshot_rows_kept": len(snapshot_keep),
        }
        if not apply:
            result["mode"] = "dry-run"
            return result

        result["backup"] = str(_backup(path))
        for row in fact_delete:
            db.delete(row)
        for row in snapshot_delete:
            db.delete(row)
        for row in answer_delete:
            db.delete(row)
        for row in fact_keep:
            row.version = 1
        for row in snapshot_keep:
            row.version = 1
        for row in answer_keep:
            row.version = 1
        for user in users:
            user.profile_version = 1
        db.commit()
        result["mode"] = "applied"
        return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Apply the consolidation after reporting the exact target")
    args = parser.parse_args()
    print(consolidate(args.apply))


if __name__ == "__main__":
    main()
