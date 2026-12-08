import json

from langchain_core.tools import tool

from app.tools.interfaces import RunbookSearch


def make_runbook_tools(searcher: RunbookSearch) -> list:
    @tool
    def search_runbooks(query: str) -> str:
        """Search company runbooks. Describe the problem, e.g. 'disk full no space left'.
        Returns matching runbooks with symptoms, checks and fixes. Follow their fix steps."""
        results = searcher.search(query, k=2)
        if not results:
            return "No runbook matched. Rely on the evidence you collected."
        return json.dumps([{"title": r["title"], "text": r["text"]} for r in results])

    return [search_runbooks]
