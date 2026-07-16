from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_lever_native_choice_scanner_and_executor_regression() -> None:
    node = shutil.which("node")
    assert node, "Node.js is required to exercise the browser content script"
    result = subprocess.run(
        [node, "--test", str(ROOT / "tests/extension_lever_native_choices.test.mjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
