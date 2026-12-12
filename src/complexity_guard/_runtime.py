"""Локальные предупреждения о нагрузке и лишних преобразованиях."""

import ast
from typing import TYPE_CHECKING

from ._diagnostics import display
from ._facts import SMALL
from ._values import call_argument, reference

if TYPE_CHECKING:
    from ._flow import Repeat
    from .checker import ComplexityChecker

_SESSIONS = {"session", "async_session"}
_REQUEST_METHODS = (
    "request",
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "head",
    "options",
)
_BLOCKING = {
    "time.sleep",
    "subprocess.run",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    *(
        f"{namespace}.{method}"
        for namespace in ("requests", "requests.api")
        for method in _REQUEST_METHODS
    ),
}
_CONTAINERS = {"list", "tuple", "dict", "set", "frozenset", "deque", "sequence"}


def check_call(checker: "ComplexityChecker", node: ast.Call) -> None:
    called = reference(node.func, checker.facts)
    if checker.in_async_function:
        if called in _BLOCKING:
            report(checker, "CG018", node)
        check_fanout(checker, node, called)
    if isinstance(node.func, ast.Attribute):
        check_sql(checker, node)
    if called in {"sum", "min", "max"}:
        check_repeated_scan(checker, node)
    if called in {"json.loads", "json.dumps"}:
        check_json(checker, node, called)


def report(
    checker: "ComplexityChecker",
    code: str,
    node: ast.Call,
    loop: "Repeat | None" = None,
) -> None:
    label = display(node.func)
    checker.report(code, node, label, loop, "warning", target=label)


def check_sql(checker: "ComplexityChecker", node: ast.Call) -> None:
    method = node.func.attr
    if method not in {"all", "fetchall"} and (
        not checker.repeats or method not in {"flush", "commit", "execute"}
    ):
        return
    receiver = checker.fact(node.func.value)
    if (
        method in {"all", "fetchall"}
        and receiver.kind == "sql_result"
        and not receiver.sql_bound
    ):
        report(checker, "CG017", node)
    if receiver.kind not in _SESSIONS:
        return
    loops = [loop for loop in checker.repeats if not (loop.small or loop.batched)]
    if not loops:
        return
    if method in {"flush", "commit"}:
        report(checker, "CG016", node, loops[0])
    elif method == "execute":
        statement = call_argument(node, 0, "statement")
        params = call_argument(node, 1, "params")
        if checker.fact(statement).kind != "sql_write" or checker.fact(params).kind in {
            "list",
            "tuple",
        }:
            return
        dependency = checker.assigned_fact(statement).iterations
        if params is not None:
            dependency |= checker.assigned_fact(params).iterations
        loop = next((loop for loop in loops if loop.node in dependency), None)
        if loop is not None:
            report(checker, "CG016", node, loop)


def check_fanout(checker: "ComplexityChecker", node: ast.Call, called: str) -> None:
    if called == "asyncio.gather":
        if any(is_dynamic_task_list(checker, arg) for arg in node.args):
            report(checker, "CG019", node)
        return
    if node is checker.directly_awaited or not (
        called == "asyncio.create_task"
        or isinstance(node.func, ast.Attribute)
        and node.func.attr == "create_task"
        and checker.fact(node.func.value).kind == "task_group"
    ):
        return
    loop = next(
        (
            loop
            for loop in checker.repeats
            if not (loop.bounded or bounded_iterable(checker, loop.source))
        ),
        None,
    )
    if loop is not None:
        report(checker, "CG019", node, loop)


def is_dynamic_task_list(checker: "ComplexityChecker", arg: ast.expr) -> bool:
    if not isinstance(arg, ast.Starred):
        return False
    value = (
        checker.fact(arg.value).origin if isinstance(arg.value, ast.Name) else arg.value
    )
    if not isinstance(value, (ast.ListComp, ast.GeneratorExp)) or not isinstance(
        value.elt, ast.Call
    ):
        return False
    # create_task inside this generator already receives a warning if it is unbounded.
    if reference(value.elt.func, checker.facts) == "asyncio.create_task":
        return False
    return any(
        not bounded_iterable(checker, generator.iter) for generator in value.generators
    )


def bounded_iterable(checker: "ComplexityChecker", value: ast.AST | None) -> bool:
    fact = checker.fact(value)
    if fact.size is not None:
        return True
    if fact.kind == "range" and range_has_cap(checker, fact.origin):
        return True
    if isinstance(value, ast.Name):
        return any(
            loop.batched and value.id in loop.targets for loop in checker.repeats
        )
    return (
        isinstance(value, ast.Subscript)
        and isinstance(value.slice, ast.Slice)
        and value.slice.lower is None
        and value.slice.step is None
        and (size := checker.fact(value.slice.upper).integer) is not None
        and size >= 0
    )


def range_has_cap(checker: "ComplexityChecker", origin: ast.AST | None) -> bool:
    if not isinstance(origin, ast.Call) or len(origin.args) != 1 or origin.keywords:
        return False
    limit = origin.args[0]
    minimum = limit if isinstance(limit, ast.Call) else checker.fact(limit).origin
    if (
        not isinstance(minimum, ast.Call)
        or reference(minimum.func, checker.facts) != "min"
        or minimum.keywords
    ):
        return False
    # A configured integer parameter or literal in min() bounds the worker count.
    for arg in minimum.args:
        if not isinstance(arg, (ast.Constant, ast.Name)):
            continue
        fact = checker.fact(arg)
        if fact.integer is not None or (
            fact.kind == "int" and isinstance(fact.origin, ast.arg)
        ):
            return True
    return False


def check_repeated_scan(checker: "ComplexityChecker", node: ast.Call) -> None:
    if not checker.repeats or len(node.args) != 1 or node.keywords:
        return
    source = node.args[0]
    if not isinstance(source, ast.Name):
        return
    fact = checker.fact(source)
    if fact.kind not in _CONTAINERS or fact.size is not None and fact.size <= SMALL:
        return
    loop = checker.stable_repeat({source.id})
    if loop is not None:
        report(checker, "CG020", node, loop)


def check_json(checker: "ComplexityChecker", node: ast.Call, called: str) -> None:
    if len(node.args) != 1 or not isinstance(inner := node.args[0], ast.Call):
        return
    if (
        called == "json.loads"
        and reference(inner.func, checker.facts) == "json.dumps"
        or called == "json.dumps"
        and isinstance(inner.func, ast.Attribute)
        and inner.func.attr == "model_dump_json"
    ):
        report(checker, "CG021", node)
