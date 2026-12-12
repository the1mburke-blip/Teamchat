"""Triage UI page checks (docs/factory/index.html repurposed from Gemini factory)."""
from pathlib import Path

PAGE = Path(__file__).resolve().parent.parent / "docs" / "factory" / "index.html"


def test_triage_ui_markers():
    html = PAGE.read_text(encoding="utf-8")
    assert "Triage — Hybrid" in html
    assert "triage-agent-task" in html
    assert "generativelanguage.googleapis.com" in html
    assert "Gemini Code Factory" not in html
