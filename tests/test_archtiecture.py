import ast
from pathlib import Path


def imported_modules(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def test_agents_and_tools_never_import_adapters():
    for folder in ("app/agents", "app/tools"):
        for path in Path(folder).glob("*.py"):
            for module in imported_modules(path):
                assert not module.startswith("app.adapters"), f"{path} imports {module}"
