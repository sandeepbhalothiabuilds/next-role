from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_extension_background_answer_save() -> None:
    node = shutil.which("node")
    assert node, "Node.js is required to test the extension panel"
    result = subprocess.run(
        [node, "--test", str(ROOT / "tests/extension_panel_batch.test.mjs"), str(ROOT / "tests/extension_identity_sync.test.mjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
