"""Validation errors never carry another exception's text.

The console and the update and retention pages show the text of
``DomainValidationError`` and ``OperatorFormError`` to the operator. Those
messages are written for the person who typed a value, which is why four CodeQL
"stack trace exposure" alerts were dismissed (u64-security, strugglebus-work
35502). This test keeps that true: inside an ``except ... as name`` block, a
raise of either class (or a subclass) must not use ``name`` in its arguments,
so library or OS error text can never reach a page through them.
"""

from __future__ import annotations

import ast
from pathlib import Path

import strugglebus

SOURCE = Path(strugglebus.__file__).resolve().parent
GUARDED = {
    "DomainValidationError",
    "OperatorFormError",
    "CatchUpUnavailableError",
    "CatchUpCapacityError",
    "MessageTooLargeError",
    "UnknownMentionError",
}


def _class_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _uses(node: ast.AST, name: str) -> bool:
    return any(isinstance(item, ast.Name) and item.id == name for item in ast.walk(node))


def _findings(tree: ast.AST, path: Path) -> list[str]:
    found = []
    for handler in ast.walk(tree):
        if not isinstance(handler, ast.ExceptHandler) or handler.name is None:
            continue
        for statement in handler.body:
            for raised in ast.walk(statement):
                if not isinstance(raised, ast.Raise) or not isinstance(raised.exc, ast.Call):
                    continue
                if _class_name(raised.exc.func) not in GUARDED:
                    continue
                parts = [*raised.exc.args, *(keyword.value for keyword in raised.exc.keywords)]
                if any(_uses(part, handler.name) for part in parts):
                    found.append(f"{path.relative_to(SOURCE)}:{raised.lineno}")
    return found


def test_guarded_classes_exist() -> None:
    from strugglebus import errors, operator_auth

    for name in GUARDED:
        assert hasattr(errors, name) or hasattr(operator_auth, name), name


def test_no_validation_error_is_built_from_a_caught_exception() -> None:
    found = []
    for path in sorted(SOURCE.rglob("*.py")):
        found += _findings(ast.parse(path.read_text(encoding="utf-8"), str(path)), path)
    assert found == [], (
        "A validation error shown to the operator is built from another "
        f"exception's text: {found}. Use fixed text and log the detail instead."
    )


def test_the_check_catches_the_pattern_it_guards() -> None:
    sample = ast.parse(
        "try:\n    pass\nexcept OSError as error:\n"
        "    raise DomainValidationError(f'bad: {error}') from error\n"
    )
    assert _findings(sample, SOURCE / "sample.py") == ["sample.py:4"]
    safe = ast.parse(
        "try:\n    pass\nexcept OSError as error:\n"
        "    raise DomainValidationError('bad value') from error\n"
    )
    assert _findings(safe, SOURCE / "sample.py") == []
