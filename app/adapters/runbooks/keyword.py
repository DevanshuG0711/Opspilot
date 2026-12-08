import re
from pathlib import Path

WORD = re.compile(r"[a-z0-9_]+")
STOPWORDS = {"the", "a", "an", "and", "or", "of", "to", "is", "on", "in", "for", "with", "not"}


def words(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in STOPWORDS}


class KeywordRunbooks:
    """Scores each runbook by how many query words it contains."""

    def __init__(self, folder: Path):
        self.docs = []
        for path in sorted(Path(folder).glob("*.md")):
            text = path.read_text(encoding="utf-8")
            title = text.splitlines()[0].lstrip("# ").strip()
            self.docs.append(
                {"title": title, "file": path.name, "text": text, "words": words(text)}
            )

    def search(self, query: str, k: int = 2) -> list[dict]:
        q = words(query)
        scored = []
        for doc in self.docs:
            score = len(q & doc["words"])
            if score > 0:
                scored.append(
                    {
                        "title": doc["title"],
                        "file": doc["file"],
                        "text": doc["text"],
                        "score": score,
                    }
                )
        scored.sort(key=lambda d: d["score"], reverse=True)
        return scored[:k]
