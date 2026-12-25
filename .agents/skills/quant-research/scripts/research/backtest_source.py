"""Adapted from liuli195/Quant-Trading jq_automation/local.py (e3e3df87)."""

import ast
import re
from typing import Any

from scripts.joinquant_sync.archive import detect_attribution_writer


class LocalCheckError(ValueError):
    pass


def _build_param_replacements(
    code: str, overrides: dict[str, Any]
) -> list[tuple[int, int, str]]:
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise LocalCheckError(f"Strategy file is not valid Python: {exc}") from exc

    set_parameter = next(
        (
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == "set_parameter"
        ),
        None,
    )
    if set_parameter is None:
        raise LocalCheckError("set_parameter function not found in strategy file")

    all_g_names = {name for node in ast.walk(tree) for name in _assigned_g_names(node)}
    parameter_assignments: dict[str, ast.AST] = {}
    duplicates: set[str] = set()
    for node in ast.walk(set_parameter):
        for name in _assigned_g_names(node):
            if name in parameter_assignments:
                duplicates.add(name)
            parameter_assignments[name] = node

    replacements = []
    for name, value in overrides.items():
        node = parameter_assignments.get(name)
        if node is None:
            if name in all_g_names:
                raise LocalCheckError(
                    f"g.{name} exists outside set_parameter; refusing to override non-parameter assignment"
                )
            raise LocalCheckError(f"Parameter g.{name} not found in set_parameter")
        if name in duplicates:
            raise LocalCheckError(
                f"Parameter g.{name} is assigned more than once in set_parameter"
            )
        end_lineno = getattr(node, "end_lineno", None)
        if end_lineno is None:
            raise LocalCheckError(
                f"Cannot determine source span for parameter g.{name}"
            )
        if (
            end_lineno != node.lineno
            or not isinstance(node, ast.Assign)
            or len(node.targets) != 1
            or node not in set_parameter.body
            or code.splitlines()[node.lineno - 1]
            .encode()[node.end_col_offset :]
            .strip()
            .split(b"#")[0]
            .strip()
        ):
            raise LocalCheckError(
                f"Parameter g.{name} uses a multi-line assignment; override it manually or keep it on one line"
            )
        indent = " " * node.col_offset
        replacements.append(
            (node.lineno, end_lineno, f"{indent}g.{name} = {repr(value)}")
        )
    return replacements


def _assigned_g_names(node: ast.AST) -> list[str]:
    targets: list[ast.AST] = []
    if isinstance(node, ast.Assign):
        targets = list(node.targets)
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]

    names = []
    for target in targets:
        if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.value.id == "g"
        ):
            names.append(target.attr)
    return names


def prepare_code(code, changes, token):
    if not re.fullmatch(r"[a-z0-9-]{1,64}", token):
        raise LocalCheckError("invalid execution marker")
    lines = code.splitlines(keepends=True)
    for index, _, replacement in _build_param_replacements(code, changes):
        lines[index - 1] = replacement + "\n"
    result, count = re.subn(
        r"""(?m)^JQ_AUTO_AUDIT_TOKEN[ \t]*=[ \t]*['"][^'"\r\n]*['"][ \t]*$""",
        f"JQ_AUTO_AUDIT_TOKEN = {token!r}",
        "".join(lines),
    )
    if (
        count != 1
        or detect_attribution_writer(result)["path"] != f"jq_auto_audit/{token}.jsonl"
    ):
        raise LocalCheckError("cannot isolate audit output")
    # Use the archived strategy's existing no-notification fallback in test copies.
    guard = "try:\n    import FeishuRelayTools\nexcept ImportError:\n    FeishuRelayTools = None"
    if result.count(guard) != 1:
        raise LocalCheckError("unknown notification dependency")
    result = result.replace(guard, "FeishuRelayTools = None")
    for node in ast.walk(ast.parse(result)):
        if isinstance(node, ast.ImportFrom) and (
            node.level or node.module != "datetime"
        ):
            raise LocalCheckError("unverified module")
        if isinstance(node, ast.Import) and any(
            alias.name not in {"json", "numpy", "pandas"} for alias in node.names
        ):
            raise LocalCheckError("unverified module")
    compile(result, "<upload-preview>", "exec")
    return result
