"""Сводки чтений SQLAlchemy и перенос зависимостей между вызовами."""

import ast
from collections import defaultdict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable as Callback

from ._call_index import AWAIT, Callable, Callsite, path_of
from ._diagnostics import Violation, display, message

if TYPE_CHECKING:
    from ._call_analysis import Edge, Graph
    from ._flow import FlowVisitor

_STATEMENTS = {"execute", "scalar", "scalars", "stream", "stream_scalars"}
_IDENTITIES = {"get", "get_one", "refresh"}


@dataclass(frozen=True)
class Dependency:
    parameters: frozenset[str] = frozenset()
    loops: frozenset[int] = frozenset()


def merge(parts: list[Dependency]) -> Dependency:
    return Dependency(
        frozenset().union(*(part.parameters for part in parts)),
        frozenset().union(*(part.loops for part in parts)),
    )


@dataclass(frozen=True)
class Arguments:
    positional: tuple[Dependency, ...]
    keywords: tuple[tuple[str, Dependency], ...]

    def resolve(self, fn: Callable, bound: bool, names: frozenset[str]) -> Dependency:
        positionals = fn.positionals[bound:]
        arguments = {
            parameter: value for parameter, value in zip(positionals, self.positional)
            if parameter in names
        }
        arguments.update(
            (parameter, value) for parameter, value in self.keywords
            if parameter in names and parameter in fn.parameters
        )
        return merge(list(arguments.values()))


@dataclass(frozen=True)
class Read:
    label: str
    dependency: Dependency
    asynchronous: bool


@dataclass(frozen=True)
class Hints:
    arguments: Arguments
    read: Read | None


class SqlFacts:
    """Сохранить аргументы и известные чтения из локального анализа выражений."""

    def __init__(self) -> None:
        self.hints: dict[tuple[int, int], Hints] = {}
        self.repositories: dict[tuple[int, int], tuple[str, ...]] = {}

    def visit_call(self, flow: "FlowVisitor", node: ast.Call) -> None:
        if known := self.repository(flow, node):
            self.repositories[node.lineno, node.col_offset] = known
        if not path_of(node.func) and not (
            isinstance(node.func, ast.Attribute) and self.repository(flow, node.func.value)
        ):
            return
        args = tuple(self.dependency(flow, arg) for arg in node.args)
        keywords = tuple((kw.arg, self.dependency(flow, kw.value)) for kw in node.keywords if kw.arg is not None)
        arguments = Arguments(args, keywords)
        read = self.read(flow, node, arguments)
        if read is not None or any(dep.parameters or dep.loops for dep in (*args, *(d for _, d in keywords))):
            self.hints[node.lineno, node.col_offset] = Hints(arguments, read)

    @staticmethod
    def repository(flow: "FlowVisitor", node: ast.AST) -> tuple[str, ...]:
        if (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get_repo" and flow.fact(node.func.value).kind == "unit_of_work"
            and len(node.args) == 1 and not node.keywords
        ):
            return path_of(node.args[0])
        return ()

    @staticmethod
    def dependency(flow: "FlowVisitor", node: ast.AST) -> Dependency:
        if isinstance(node, ast.Starred):
            return Dependency()
        fact = flow.assigned_fact(node)
        return Dependency(fact.parameters, frozenset(
            repeat.line for repeat in flow.repeats
            if not (repeat.small or repeat.batched) and repeat.node in fact.iterations
        ))

    def read(self, flow: "FlowVisitor", node: ast.Call, args: Arguments) -> Read | None:
        if not isinstance(node.func, ast.Attribute):
            return None
        method = node.func.attr
        session = flow.fact(node.func.value).kind
        if session not in {"session", "async_session"} or method not in _STATEMENTS | _IDENTITIES:
            return None
        if method in _STATEMENTS:
            statement = node.args[0] if node.args else next(
                (kw.value for kw in node.keywords if kw.arg == "statement"), None,
            )
            if flow.fact(statement).kind != "select":
                return None
            values = [*args.positional[:2], *(dep for key, dep in args.keywords if key in {"statement", "params"})]
        else:
            values = [*args.positional[:2], *(dep for key, dep in args.keywords if key in {"entity", "ident", "instance"})]
        dependency = merge(values)
        if not (dependency.parameters or dependency.loops):
            return None
        return Read(display(node.func), dependency, session == "async_session")


@dataclass(frozen=True)
class Origin:
    function: Callable
    site: Callsite
    read: Read


@dataclass(frozen=True)
class Trace:
    origin: Origin
    parameters: frozenset[str]
    edges: tuple["Edge", ...] = ()


def sql_violations(
    graph: "Graph", hints: dict[Path, SqlFacts], lang: str,
    scheduled: Callback[[Callsite], bool],
    changed: Callback[[Callable, Callsite, Origin, tuple["Edge", ...]], bool],
    suppressed: Callback[[Path, int], bool],
) -> list[tuple[Path, Violation]]:
    reverse: dict[Callable, list[tuple[Callable, "Edge", Arguments]]] = defaultdict(list)
    queue = deque()
    tracked: set[tuple[Callable, Path, int, int, frozenset[str]]] = set()
    reported = set()
    findings = []

    def queue_summary(fn: Callable, trace: Trace) -> None:
        names = trace.parameters.intersection(fn.parameters)
        if not names:
            return
        root = trace.origin
        key = fn, root.function.scope.filename, root.site.line, root.site.column, names
        if key in tracked:
            return
        tracked.add(key)
        queue.append((fn, Trace(root, names, trace.edges)))

    def issue(fn: Callable, site: Callsite, root: Origin, edges: tuple["Edge", ...], dependency: Dependency) -> None:
        if not dependency.loops or suppressed(site.scope.filename, site.line) or not changed(fn, site, root, edges):
            return
        path, read_path = fn.scope.filename, root.function.scope.filename
        key = path, site.line, site.column, read_path, root.site.line, root.site.column
        if key in reported:
            return
        reported.add(key)
        loop_line = min(dependency.loops)
        loop = "Цикл" if lang == "ru" else "Loop"
        chain = (
            f"{loop} {path.as_posix()}:{loop_line}",
            *(f"{edge.target.name}()" for edge in edges),
            f"{root.read.label} {read_path.as_posix()}:{root.site.line}",
        )
        text = message(lang, "CG012", loop_line, target=root.read.label)
        if edges:
            text += " " + " → ".join(chain)
        findings.append((path, Violation(
            "CG012", site.line, site.column + 1, text, root.read.label, loop_line, "warning",
            call_chain=chain, reason="argument-depends-on-loop-item",
        )))

    for fn, edges in graph.items():
        local = hints[fn.scope.filename].hints
        for edge in edges:
            site = edge.site
            if hint := local.get((site.line, site.column)):
                reverse[edge.target].append((fn, edge, hint.arguments))
        for site in fn.calls:
            hint = local.get((site.line, site.column))
            if hint is None or (read := hint.read) is None:
                continue
            if read.asynchronous and site.use != AWAIT and (site.scheduled is None or not scheduled(site)):
                continue
            root = Origin(fn, site, read)
            issue(fn, site, root, (), read.dependency)
            queue_summary(fn, Trace(root, read.dependency.parameters))

    while queue:
        fn, trace = queue.popleft()
        for caller, edge, arguments in reverse[fn]:
            if caller is trace.origin.function or any(caller is item.target for item in trace.edges):
                continue
            dependency = arguments.resolve(fn, edge.bound_receiver, trace.parameters)
            chain = (edge, *trace.edges)
            issue(caller, edge.site, trace.origin, chain, dependency)
            queue_summary(caller, Trace(trace.origin, dependency.parameters, chain))
    return findings
