from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_workday_option_matching_uses_visible_semantics_without_first_option_fallback():
    node = shutil.which("node")
    assert node, "Node.js is required to test the Manifest V3 content-script matcher"
    result = subprocess.run(
        [node, str(ROOT / "tests" / "extension_option_matching.test.cjs")],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Workday option-matching regressions passed" in result.stdout
