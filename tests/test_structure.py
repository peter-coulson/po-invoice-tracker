"""The shape of the code: a pure core, config outside the code, inputs as events, frozen tests."""

import ast
import hashlib
import inspect
from pathlib import Path

from tracker import core
from tracker.app import Tracker

ROOT = Path(__file__).resolve().parent.parent
CORE = [ROOT / "tracker" / "core.py", ROOT / "tracker" / "models.py"]
CODE = sorted((ROOT / "tracker").glob("*.py")) + sorted((ROOT / "demo").glob("*.py"))

ALLOWED_CORE_IMPORTS = {
    "__future__", "datetime", "typing", "pydantic", "dataclasses", "enum", "re", "string", "math",
    "collections", "itertools", "functools", "email.utils", "tracker.models", "tracker.core",
}
CLOCK_CALLS = {"now", "today", "utcnow", "time", "monotonic", "perf_counter"}


def tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(), filename=str(path))


def imports(mod: ast.Module) -> set[str]:
    names = set()
    for node in ast.walk(mod):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    return names


def docstrings(mod: ast.Module) -> set[int]:
    ids = set()
    for node in ast.walk(mod):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def test_core_imports_no_io():
    for path in CORE:
        bad = {n for n in imports(tree(path)) if n not in ALLOWED_CORE_IMPORTS}
        assert not bad, f"{path.name} imports {bad}"


def test_core_never_reads_the_clock_or_files():
    for path in CORE:
        for node in ast.walk(tree(path)):
            if isinstance(node, ast.Call):
                f = node.func
                name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
                assert name not in CLOCK_CALLS, f"{path.name}:{node.lineno} calls {name}()"
                assert name not in {"open", "print", "input", "exec", "eval", "__import__"}, \
                    f"{path.name}:{node.lineno} calls {name}()"


def test_core_takes_the_date_as_input():
    assert "today" in inspect.signature(core.handle).parameters
    assert "today" in inspect.signature(core.run_daily).parameters


def test_no_literal_day_counts_in_core():
    """Day counts come from settings. 0, 1 and 100 (pence) are the only numbers allowed."""
    for path in CORE:
        for node in ast.walk(tree(path)):
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                assert node.value in (0, 1, 100), f"{path.name}:{node.lineno} has the number {node.value}"


def test_no_customer_facing_text_in_code():
    """Wording lives in config/templates. No string of five or more words in any module."""
    for path in CODE:
        mod = tree(path)
        skip = docstrings(mod)
        for node in ast.walk(mod):
            if isinstance(node, ast.JoinedStr):
                text = " ".join(v.value for v in node.values if isinstance(v, ast.Constant))
                parts = node.values
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
                text, parts = node.value, None
            else:
                continue
            assert len(text.split()) < 5, f"{path.name}:{node.lineno} has text: {text[:60]!r}"


def test_tracker_only_takes_events():
    """Every input enters as an event: the service's only inputs are handle(event) and run_daily(today)."""
    public = {n for n, v in inspect.getmembers(Tracker) if not n.startswith("_") and callable(v)}
    assert public == {"handle", "run_daily"}, public


def test_demo_goes_through_adapters():
    """The demo builds raw inputs and uses the adapters. It never calls the core directly."""
    names = imports(tree(ROOT / "demo" / "server.py"))
    assert "tracker.core" not in names
    assert "tracker.adapters" in names


FROZEN_MANIFEST = ROOT / "tests" / "FROZEN.sha256"


def frozen_files():
    for top in ("tests", "evals"):
        for p in sorted((ROOT / top).rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts and p != FROZEN_MANIFEST:
                yield p


def digest() -> str:
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(ROOT)}" for p in frozen_files()]
    return "\n".join(lines) + "\n"


def test_tests_and_evals_are_frozen():
    assert FROZEN_MANIFEST.exists(), "manifest missing"
    assert digest() == FROZEN_MANIFEST.read_text(), "tests/ or evals/ changed since Gate 0"
