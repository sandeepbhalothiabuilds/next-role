"""Audit a local resume corpus through the deterministic extraction boundary.

This intentionally does not call a paid model. It is a fast regression gate
for file readability, role boundaries, dates, education, skills, and the
attribute catalog. The live upload endpoint remains the model-assisted test.

Usage:
    python scripts/validate_resume_corpus.py "C:\\path\\to\\resumes"
    python scripts/validate_resume_corpus.py "C:\\path\\to\\resumes" --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# ``python scripts/...`` puts the scripts directory, rather than the project
# root, on sys.path. Keep the command usable exactly as documented.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from apps.api.nextrole.resume_parser import (
    complete_attribute_inventory,
    extract_resume_text,
    structured_resume_profile,
)

MIME_TYPES = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def audit_file(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {"file": path.name, "format": path.suffix.lower()}
    try:
        text = extract_resume_text(path.name, MIME_TYPES[path.suffix.lower()], path.read_bytes())
        profile = structured_resume_profile(text)
        inventory = complete_attribute_inventory(profile)
        result.update(
            {
                "status": "ok",
                "characters": len(text),
                "name": profile.full_name,
                "experience_count": len(profile.experiences),
                "education_count": len(profile.education),
                "certification_count": len(profile.certifications),
                "skill_count": len(profile.skills),
                "found_attribute_count": sum(item.status == "found" for item in inventory.attributes),
                "experiences": [
                    {
                        "company": item.employer,
                        "client": item.client,
                        "role": item.title,
                        "start": item.start_date,
                        "end": item.end_date,
                        "responsibility_count": len(item.responsibilities or item.bullets),
                    }
                    for item in profile.experiences
                ],
            }
        )
    except Exception as exc:  # the report must include one bad file and continue
        result.update({"status": "error", "error": f"{type(exc).__name__}: {exc}"})
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate PDF, DOC, and DOCX resumes locally.")
    parser.add_argument("folder", type=Path, help="Folder containing resume files")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print machine-readable JSON")
    args = parser.parse_args()
    if not args.folder.is_dir():
        parser.error(f"Folder does not exist: {args.folder}")
    results = [audit_file(path) for path in sorted(args.folder.iterdir(), key=lambda item: item.name.casefold()) if path.suffix.lower() in MIME_TYPES]
    summary = {"files": len(results), "ok": sum(item["status"] == "ok" for item in results), "errors": sum(item["status"] == "error" for item in results)}
    if args.as_json:
        print(json.dumps({"summary": summary, "files": results}, ensure_ascii=False, indent=2))
    else:
        for item in results:
            if item["status"] == "ok":
                print(f"OK   {item['file']}: {item['experience_count']} experiences, {item['education_count']} education, {item['certification_count']} certifications")
            else:
                print(f"FAIL {item['file']}: {item['error']}")
        print(f"\nSummary: {summary['ok']}/{summary['files']} readable; {summary['errors']} errors")
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
