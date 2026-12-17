"""Source checks for the Qt launcher. Does not call try_launch_qt."""

from __future__ import annotations

import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
_LAUNCH = _ROOT / "qt_launch.py"
_FORBIDDEN = (
    "WindowStaysOnTopHint",
    "SetWindowLongPtrW",
    "SetProcessDpiAwarenessContext",
)


def _assert(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(message)


def _function(tree: ast.AST, name: str) -> ast.FunctionDef:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise SystemExit(f"missing {name}")


def _imports_pyside(node: ast.AST) -> bool:
    if isinstance(node, ast.ImportFrom):
        return bool(node.module and node.module.split(".")[0] == "PySide6")
    if isinstance(node, ast.Import):
        return any(alias.name.split(".")[0] == "PySide6" for alias in node.names)
    return False


def _module_imports_pyside(tree: ast.AST) -> bool:
    return any(_imports_pyside(node) for node in tree.body)


def _function_imports_pyside(func: ast.FunctionDef) -> bool:
    return any(_imports_pyside(node) for node in ast.walk(func))


def _has_quit_on_last_window_closed_false(func: ast.FunctionDef) -> bool:
    for node in ast.walk(func):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "setQuitOnLastWindowClosed":
            continue
        if len(node.args) == 1 and isinstance(node.args[0], ast.Constant) and node.args[0].value is False:
            return True
    return False


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[child] = parent
    return parents


def _is_not_shown(test: ast.AST) -> bool:
    return (
        isinstance(test, ast.UnaryOp)
        and isinstance(test.op, ast.Not)
        and isinstance(test.operand, ast.Name)
        and test.operand.id == "shown"
    )


def _false_return_guarded(func: ast.FunctionDef) -> bool:
    parents = _parents(func)
    found = False
    for node in ast.walk(func):
        if not isinstance(node, ast.Return):
            continue
        if not isinstance(node.value, ast.Constant) or node.value.value is not False:
            continue
        found = True
        current: ast.AST | None = node
        guarded = False
        while current is not None:
            current = parents.get(current)
            if isinstance(current, ast.If) and _is_not_shown(current.test):
                guarded = True
                break
        if not guarded:
            return False
    return found


def _shown_after_show(func: ast.FunctionDef) -> bool:
    show_line = None
    shown_line = None
    for node in ast.walk(func):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "show":
            show_line = node.lineno
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == "shown"
                    and isinstance(node.value, ast.Constant)
                    and node.value.value is True
                ):
                    shown_line = node.lineno
    return show_line is not None and shown_line is not None and show_line < shown_line


def _policy_before_application(func: ast.FunctionDef) -> bool:
    policy_line = None
    constructed_line = None
    for node in ast.walk(func):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr == "setHighDpiScaleFactorRoundingPolicy":
            policy_line = node.lineno
        if isinstance(node.func, ast.Name) and node.func.id == "QApplication":
            constructed_line = node.lineno
    return policy_line is not None and constructed_line is not None and policy_line < constructed_line


def _comment_on_pyside_import(text: str) -> bool:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if "PySide6" not in line or "import" not in line:
            continue
        previous = lines[index - 1] if index else ""
        return previous.lstrip().startswith("#") or "#" in line
    return False


def main() -> None:
    text = _LAUNCH.read_text(encoding="utf-8")
    tree = ast.parse(text)
    launch = _function(tree, "try_launch_qt")
    _assert(not _module_imports_pyside(tree), "PySide6 is imported at module top")
    _assert(_function_imports_pyside(launch), "PySide6 is not imported inside try_launch_qt")
    _assert(_comment_on_pyside_import(text), "PySide6 import has no reason comment")
    _assert(
        _has_quit_on_last_window_closed_false(launch),
        "setQuitOnLastWindowClosed(False) is missing",
    )
    _assert(_false_return_guarded(launch), "shown flag does not guard return False")
    _assert(_shown_after_show(launch), "shown is not set after show()")
    _assert(_policy_before_application(launch), "PassThrough policy is not set before QApplication")
    for name in _FORBIDDEN:
        _assert(name not in text, f"{name} is present")
    calls = [
        node
        for node in ast.walk(ast.parse(Path(__file__).read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
    ]
    _assert(
        not any(
            (isinstance(call.func, ast.Name) and call.func.id == "try_launch_qt")
            or (isinstance(call.func, ast.Attribute) and call.func.attr == "try_launch_qt")
            for call in calls
        ),
        "test called try_launch_qt",
    )


if __name__ == "__main__":
    main()
