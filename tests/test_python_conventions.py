"""Python conventions hold under backend/ and tests/: names describe behaviour, not cards.

File names, docstrings, test names and doc headings carry no card ID. A note naming the
card that will finish pending work (e.g. "<ID> sets this on the Lambda") is allowed.
"""

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CHECKED_DIRS = [REPO_ROOT / "backend", REPO_ROOT / "tests"]

# Built from pieces so this file's own text never looks like a card ID.
_CARD_ID = "c" + "ad" + r"-?\d+"
CARD_ID = re.compile(r"(?<![a-z])" + _CARD_ID, re.IGNORECASE)
PENDING_WORK_NOTE = re.compile(
    r"(?<![a-z])" + _CARD_ID + r"\s+(must |will )?(set|sets|add|adds|finish|finishes|replace|replaces)\b",
    re.IGNORECASE,
)


def _checked_files():
    for root in CHECKED_DIRS:
        for path in sorted(root.rglob("*")):
            parts = path.relative_to(REPO_ROOT).parts
            if any(part == "__pycache__" or part.startswith(".") for part in parts):
                continue
            yield path


def _holds_card_id(text):
    return bool(CARD_ID.search(PENDING_WORK_NOTE.sub("", text)))


def _python_violations(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = [tree] + [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    for node in nodes:
        docstring = ast.get_docstring(node)
        if docstring and _holds_card_id(docstring):
            where = getattr(node, "name", "module")
            yield f"docstring of {where}"
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and CARD_ID.search(node.name):
            yield f"test or function name {node.name}"


def _markdown_violations(path):
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.lstrip().startswith("#") and _holds_card_id(line):
            yield f"heading on line {number}: {line.strip()}"


def test_no_file_under_backend_or_tests_is_named_after_a_card():
    named_after_cards = [
        str(path.relative_to(REPO_ROOT)) for path in _checked_files() if CARD_ID.search(path.name)
    ]

    assert named_after_cards == []


def test_docstrings_test_names_and_doc_headings_hold_no_card_id():
    violations = []
    for path in _checked_files():
        if path.suffix == ".py":
            found = _python_violations(path)
        elif path.suffix == ".md":
            found = _markdown_violations(path)
        else:
            continue
        relative = path.relative_to(REPO_ROOT)
        violations.extend(f"{relative}: {problem}" for problem in found)

    assert violations == []
