from pathlib import Path

from app.adapters.runbooks.keyword import KeywordRunbooks
from app.tools.runbook_tools import make_runbook_tools

RUNBOOKS = Path("data/runbooks")


def test_error_code_finds_the_right_runbook():
    top = KeywordRunbooks(RUNBOOKS).search("payments errors db_pool_exhausted", k=1)
    assert top[0]["file"] == "db_pool_exhausted.md"


def test_disk_symptom_finds_disk_runbook():
    top = KeywordRunbooks(RUNBOOKS).search("no space left on device", k=1)
    assert top[0]["file"] == "disk_full.md"


def test_unrelated_query_returns_nothing():
    assert KeywordRunbooks(RUNBOOKS).search("banana smoothie recipe") == []


def test_tool_returns_friendly_text_when_nothing_matches():
    tool = make_runbook_tools(KeywordRunbooks(RUNBOOKS))[0]
    assert "No runbook matched" in tool.invoke({"query": "banana smoothie"})
