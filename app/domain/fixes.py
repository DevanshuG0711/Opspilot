"""Code fixes (R6): a fix is a list of search/replace edits on the files of one release.

Edits are applied by plain code, never by the LLM: each `old` text must occur exactly once in
its file (so an edit cannot land somewhere unexpected), and only allowed source paths of the
release can be changed.
"""

from pydantic import BaseModel, Field

from app.domain.code import allowed_path


class Edit(BaseModel):
    file: str = Field(description="relative path of an existing file, e.g. app/config.py")
    old: str = Field(description="exact text to replace; must occur exactly once in the file")
    new: str = Field(description="the replacement text")


def apply_edits(files: dict[str, str], edits: list[Edit]) -> dict[str, str]:
    """Return a copy of `files` (path -> text) with every edit applied, in order."""
    changed = dict(files)
    for n, edit in enumerate(edits, start=1):
        if not allowed_path(edit.file):
            raise ValueError(f"edit {n}: path not allowed: {edit.file!r}")
        if edit.file not in changed:
            raise ValueError(f"edit {n}: no file {edit.file!r} in this release")
        if not edit.old:
            raise ValueError(f"edit {n}: old text is empty")
        found = changed[edit.file].count(edit.old)
        if found != 1:
            raise ValueError(f"edit {n}: old text occurs {found} times in {edit.file}, not once")
        changed[edit.file] = changed[edit.file].replace(edit.old, edit.new)
    return changed
