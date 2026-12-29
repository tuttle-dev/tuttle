"""The layers of the core, as CONTRIBUTING.md describes them: nothing below ``tuttle/app/`` imports from it."""

import ast
from pathlib import Path

import tuttle

ROOT = Path(tuttle.__file__).parent
APP = ROOT / "app"
# The RPC server is the layer above.
ABOVE = {ROOT / "rpc_server.py"}


def _imported_modules(path: Path) -> set[str]:
    """The full names of all modules and names a file imports, also inside functions."""
    package = ("tuttle", *path.relative_to(ROOT).parent.parts)
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else ()
            module = ".".join([*base, *([node.module] if node.module else [])])
            found |= {f"{module}.{alias.name}" for alias in node.names}
    return found


def test_nothing_below_the_intents_imports_from_them():
    """Calculations, documents, storage and the model work without the code that answers the UI."""
    below = [p for p in ROOT.rglob("*.py") if p not in ABOVE and not p.is_relative_to(APP)]
    assert len(below) > 20
    wrong = {
        str(p.relative_to(ROOT)): sorted(m for m in _imported_modules(p) if f"{m}.".startswith("tuttle.app."))
        for p in below
        if any(f"{m}.".startswith("tuttle.app.") for m in _imported_modules(p))
    }
    assert not wrong, f"These modules import from tuttle/app/: {wrong}"
