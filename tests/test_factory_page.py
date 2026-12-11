"""Mocked browser tests for docs/factory/index.html (no live Gemini calls).

Skipped when node + playwright (and a chromium) are not available.
Scenarios: load balancing, failures, tier/403 handling (test2); stall + rethink (test3);
lead failover, plan fallback, auto-rethink (test4); search grounding + clock (test5).
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "factory" / "index.html"
SUITES = sorted((ROOT / "tests" / "factory_page").glob("*.cjs"))


def _node_path():
    node = shutil.which("node")
    npm = shutil.which("npm")
    if not node or not npm:
        return None
    root = subprocess.run([npm, "root", "-g"], capture_output=True, text=True).stdout.strip()
    probe = subprocess.run([node, "-e", "require('playwright')"], capture_output=True,
                           env={**os.environ, "NODE_PATH": root})
    return root if probe.returncode == 0 else None


@pytest.mark.parametrize("suite", SUITES, ids=[s.stem for s in SUITES])
def test_factory_page_suite(suite):
    root = _node_path()
    if root is None:
        pytest.skip("node/playwright not available")
    r = subprocess.run(["node", str(suite), str(PAGE), os.devnull], capture_output=True, text=True,
                       env={**os.environ, "NODE_PATH": root}, timeout=240)
    assert "FAIL" not in r.stdout, r.stdout
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok" in r.stdout
