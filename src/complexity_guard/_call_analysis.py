"""Связывание объявлений и проверки сложности по цепочкам вызовов."""

from collections import Counter
from dataclasses import dataclass, field, replace
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
from typing import Iterator

from ._call_index import AWAIT, CONSUME, Alias, Binding, Callable, Callsite, Imported, Index, LoopSite, Name, Receiver, Repository, Scope, TaskGroup
from ._diagnostics import AcceptedCall, Violation, message, suppressed
from ._sql_reads import SqlFacts, sql_violations
from .config import Config


@dataclass(frozen=True)
class Module:
    index: Index
    reviews: dict[int, tuple[int, str, int]]
    sql: SqlFacts | None = None
    suppressions: dict[int, set[str]] | None = None
    accepted_calls: dict[int, AcceptedCall] = field(default_factory=dict)


@dataclass(frozen=True)
class Target:
    value: Callable | Scope
    stored: bool = False
    certain: bool = True
    bound_receiver: bool = False
    imports: tuple[tuple[Path, int], ...] = ()


def bind_receiver(target: Target | None) -> Target | None:
    if target is None or not isinstance(target.value, Callable) or target.value.staticmethod:
        return target
    return replace(target, bound_receiver=True)


def binding(scope: Scope, name: str) -> tuple[Scope, Binding] | None:
    while scope is not None:
        if name in scope.external:
            return scope, Binding(None, 0)
        if name in scope.bindings:
            return scope, scope.bindings[name]
        if "*" in scope.bindings:
            return scope, Binding(None, 0)
        scope = scope.parent
    return None


class Resolver:
    """Разрешить однозначные имена по переданным файлам и лексическим областям."""

    def __init__(self, modules: list[Module], *, imports: bool) -> None:
        self.imports = imports
        self.names: dict[Name, Scope | None] = {}
        self.packages: dict[Path, Name] = {}
        if imports:
            self.register_modules(modules)

    def register_modules(self, modules: list[Module]) -> None:
        paths = {module.index.root.scope.filename.resolve() for module in modules}
        cwd = Path.cwd()
        try:
            common = Path(os.path.commonpath([path.parent for path in paths]))
        except ValueError:
            common = None
        for module in modules:
            scope = module.index.root.scope
            path = scope.filename.resolve()
            package_file = path.name == "__init__.py"
            root = path.parent
            while root.parent != root and root / "__init__.py" in paths:
                root = root.parent
            if root == path.parent and not package_file:
                if path.is_relative_to(cwd):
                    root = cwd
                elif common is not None:
                    root = common
            parts = path.relative_to(root).with_suffix("").parts
            if parts[0] == "src" and len(parts) > 1 and root / "src" / "__init__.py" not in paths:
                parts = parts[1:]
            if package_file:
                parts = parts[:-1]
            self.packages[scope.filename] = parts if package_file else parts[:-1]
            if parts:
                self.names[parts] = None if parts in self.names else scope

    def call(self, site: Callsite) -> "Edge | None":
        use = site.use
        if site.guards and any(binding(scope, name) is not None for scope, name in site.guards):
            use = 0
        scheduled = site.scheduled is not None and self.is_scheduled(site)
        if scheduled:
            use = AWAIT
        if isinstance(site.target, Callable):
            target = Target(site.target)
        elif isinstance(site.target, Repository):
            target = self.resolve(site.scope, site.target.target, visible_until=site.line)
            if target is not None:
                target = bind_receiver(target)
        else:
            target = self.resolve(site.scope, site.target, visible_until=site.line)
        if target is None or not isinstance(target.value, Callable) or target.stored != site.from_object:
            return None
        fn = target.value
        if fn.generator and use != CONSUME or fn.asynchronous and not fn.generator and use != AWAIT:
            return None
        if not (fn.generator or fn.asynchronous) and target.stored:
            return None
        synchronous = not scheduled and (not fn.asynchronous or site.use == AWAIT or fn.generator and use == CONSUME)
        return Edge(site, fn, synchronous and target.certain and site.certain, target.bound_receiver, target.imports)

    def is_scheduled(self, site: Callsite) -> bool:
        if ("asyncio",) in self.names:
            return False
        scheduled = site.scheduled
        ref = self.asyncio_reference(site.scope, scheduled.target, site.line)
        if ref == ("asyncio", "gather"):
            return isinstance(scheduled.argument, int)
        if ref == ("asyncio", "create_task"):
            return scheduled.argument in {0, "coro"}
        if len(scheduled.target) == 2 and scheduled.target[1] == "create_task":
            location = binding(site.scope, scheduled.target[0])
            if location is not None and isinstance(group := location[1].value, TaskGroup):
                return (
                    site.scope is location[0] and group.first_line <= site.line <= group.last_line
                    and scheduled.target not in location[0].mutated_members
                    and self.asyncio_reference(location[0], group.constructor, group.first_line) == ("asyncio", "TaskGroup")
                    and scheduled.argument in {0, "coro"}
                )
        return False

    @staticmethod
    def asyncio_reference(scope: Scope, path: Name, line: int) -> Name:
        seen = set()
        while path:
            head, *rest = path
            location = binding(scope, head)
            if location is None:
                return ()
            owner, item = location
            key = owner, head
            if key in seen or path in owner.mutated_members or owner is scope and item.line > line:
                return ()
            seen.add(key)
            if isinstance(item.value, Imported) and not item.value.level:
                return (*item.value.path, *rest)
            if isinstance(item.value, Alias) and not item.value.object_call:
                scope, path, line = owner, (*item.value.target, *rest), item.line
            else:
                return ()
        return ()

    def resolve(
        self, scope: Scope, path: Name, seen: set[tuple[Scope, str]] | None = None,
        visible_until: int | None = None, *, members: bool = False,
    ) -> Target | None:
        if not path:
            return None
        head, *rest = path
        item = scope.bindings.get(head)
        location = (scope, item) if members and item is not None else (None if members else binding(scope, head))
        if location is None:
            return None
        owner, item = location
        if owner is scope and visible_until is not None and item.line > visible_until:
            return None
        key = owner, head
        if seen is None:
            seen = set()
        if key in seen:
            return None
        seen.add(key)
        resolved = self.resolve_value(owner, item, path, tuple(rest), seen)
        return replace(resolved, certain=False) if resolved is not None and not item.certain else resolved

    def resolve_value(self, owner: Scope, item: Binding, path: Name, tail: Name, seen: set[tuple[Scope, str]]) -> Target | None:
        value = item.value
        if isinstance(value, Imported):
            target = self.imported(owner, value, tail, seen) if self.imports else None
            return replace(target, imports=(*target.imports, (owner.filename, item.line))) if target is not None else None
        if isinstance(value, Alias):
            target = self.resolve(owner, (*value.target, *tail), seen, item.line)
            if value.object_call and target is not None:
                return replace(target, stored=True) if not tail else None
            return target
        if isinstance(value, Repository):
            if not tail or path in owner.mutated_members:
                return None
            resolved = self.resolve(owner, (*value.target, *tail), seen, item.line)
            return bind_receiver(resolved)
        if isinstance(value, Receiver):
            if not tail or path in owner.mutated_members:
                return None
            resolved = self.resolve(value.members, tail, seen, members=True)
            return bind_receiver(resolved)
        if isinstance(value, Scope):
            if not tail:
                return Target(value)
            if path in owner.mutated_members:
                return None
            resolved = self.resolve(value, tail, seen, members=True)
            if resolved is not None and isinstance(resolved.value, Callable) and resolved.value.classmethod:
                return replace(resolved, bound_receiver=True)
            return resolved
        if isinstance(value, Callable) and not tail:
            return Target(value)
        return None

    def imported(self, scope: Scope, ref: Imported, tail: Name, seen: set[tuple[Scope, str]]) -> Target | None:
        package = self.packages.get(scope.filename, ())
        if ref.level > len(package):
            return None
        prefix = package[:len(package) + 1 - ref.level] if ref.level else ()
        path = (*prefix, *ref.path, *tail)
        for size in range(len(path), 0, -1):
            module_name = path[:size]
            if module_name not in self.names:
                continue
            module = self.names[module_name]
            if module is None:
                return None
            suffix = path[size:]
            return self.resolve(module, suffix, seen, members=True) if suffix else Target(module)
        return None


@dataclass(frozen=True)
class Edge:
    site: Callsite
    target: Callable
    certain: bool
    bound_receiver: bool
    imports: tuple[tuple[Path, int], ...] = ()


Graph = dict[Callable, list[Edge]]


@dataclass(frozen=True)
class Peak:
    depth: int
    current: Callable
    tail: "Peak | None" = None
    edge: Edge | None = None
    endpoint: LoopSite | None = None

    def functions(self) -> Iterator[Callable]:
        path = self
        while path is not None:
            yield path.current
            path = path.tail

    def edges(self) -> Iterator[Edge]:
        path = self
        while path is not None and path.edge is not None:
            yield path.edge
            path = path.tail


Changes = dict[Path, list[tuple[int, int]] | None]


@dataclass
class Search:
    current: Callable
    edges: Iterator[Edge]
    peak: Peak
    blocked: bool = False
    needs_change: bool = False


class Peaks:
    """Сохранить глубину ациклических хвостов и оборвать повтор узла в пути."""

    def __init__(self, graph: Graph, confirmed: bool = False, changes: Changes | None = None) -> None:
        self.graph = graph
        self.confirmed = confirmed
        self.changes = changes or {}
        self.cache: dict[tuple[Callable, bool], Peak] = {}

    def local(self, fn: Callable, excluded: LoopSite | None = None) -> Peak:
        best = Peak(0, fn)
        for loop in fn.loops:
            if loop is excluded:
                continue
            depth = loop.confirmed_depth if self.confirmed else len(loop.path)
            if depth > best.depth:
                best = Peak(depth, fn, endpoint=loop)
        return best

    def start(self, fn: Callable, needs_change: bool) -> Search:
        peak = Peak(0, fn) if needs_change else self.local(fn)
        return Search(fn, iter(self.graph[fn]), peak, needs_change=needs_change)

    def remaining(self, fn: Callable, needs_change: bool, edge: Edge | None = None) -> bool:
        return needs_change and not (
            callable_changed(fn, self.changes) or edge is not None and edge_changed(edge, self.changes)
        )

    def deepest(
        self, caller: Callable, target: Callable, ancestors: set[Callable] | None = None,
        needs_change: bool = False,
    ) -> Peak:
        active = {caller} if ancestors is None else ancestors.copy()
        if target in active:
            return Peak(0, target)
        pending = self.remaining(target, needs_change)
        if (cached := self.cache.get((target, pending))) is not None:
            return cached
        stack = [(None, self.start(target, pending))]
        active.add(target)
        while stack:
            incoming, step = stack[-1]
            edge = next(step.edges, None)
            if edge is not None:
                child = edge.target
                pending = self.remaining(child, step.needs_change, edge)
                if child in active:
                    step.blocked = True
                elif (cached := self.cache.get((child, pending))) is not None:
                    self.extend(step, edge, cached)
                else:
                    active.add(child)
                    stack.append((edge, self.start(child, pending)))
                continue
            stack.pop()
            active.remove(step.current)
            if not step.blocked:
                self.cache[step.current, step.needs_change] = step.peak
            if not stack:
                return step.peak
            parent = stack[-1][1]
            parent.blocked |= step.blocked
            self.extend(parent, incoming, step.peak)
        raise AssertionError("Search starts with a target")

    def extend(self, parent: Search, edge: Edge, child: Peak) -> None:
        candidate = self.prepend(parent.current, edge, child)
        if candidate.depth > parent.peak.depth:
            parent.peak = candidate

    def prepend(self, fn: Callable, edge: Edge, child: Peak) -> Peak:
        if not child.depth:
            return Peak(0, fn)
        here = edge.site.confirmed_depth if self.confirmed else edge.site.depth
        return Peak(here + child.depth, fn, child, edge)

    def alternative(self, caller: Callable, excluded: Peak, needs_change: bool) -> Peak:
        """Найти лучший путь, который расходится с принятой цепочкой хотя бы в одной точке."""
        best = Peak(0, excluded.current)
        prefix: list[tuple[Callable, Edge]] = []
        active = {caller}
        branch = excluded
        while branch is not None:
            current, skipped = branch.current, branch.edge
            active.add(current)
            needs_change = self.remaining(current, needs_change)
            candidate = Peak(0, current) if needs_change else self.local(current, excluded=branch.endpoint)
            for edge in self.graph[current]:
                if edge is skipped:
                    continue
                pending = needs_change and not edge_changed(edge, self.changes)
                child = self.deepest(current, edge.target, active, needs_change=pending)
                option = self.prepend(current, edge, child)
                if option.depth > candidate.depth:
                    candidate = option
            for fn, edge in reversed(prefix):
                candidate = self.prepend(fn, edge, candidate)
            if candidate.depth > best.depth:
                best = candidate
            if skipped is not None:
                prefix.append((current, skipped))
                needs_change = needs_change and not edge_changed(skipped, self.changes)
            branch = branch.tail
        return best


def graph_violations(
    modules: list[Module], config: Config, changes: Changes | None = None,
) -> list[tuple[Path, Violation]]:
    resolver = Resolver(modules, imports=config.call_loops in {"project", "staged"})
    functions = [fn for module in modules for fn in module.index.functions]
    for fn in functions:
        for path in fn.scope.mutated_members:
            if len(path) == 2 and (target := resolver.resolve(fn.scope, path[:1])) is not None:
                if isinstance(target.value, Scope):
                    target.value.bind(path[1])
    graph = {
        fn: [edge for site in fn.calls if (edge := resolver.call(site)) is not None]
        for fn in functions
    }
    peaks = Peaks(graph, changes=changes)
    confirmed = None
    if config.block_call_depth and config.call_loops != "off":
        recursive = recursive_functions(graph)
        confirmed = Peaks({
            fn: [
                edge for edge in edges if edge.certain and fn not in recursive and edge.target not in recursive
            ] for fn, edges in graph.items()
        }, confirmed=True, changes=changes)
    result = []
    cwd = Path.cwd()
    for module in modules:
        for fn in module.index.functions:
            path = fn.scope.filename
            if config.call_loops != "off":
                result.extend((path, v) for v in nested_calls(fn, graph, peaks, confirmed, module.reviews, module.accepted_calls, config, cwd, changes))
            if config.max_combined_complexity > 0 and fn.parent is not None and (changes is None or path in changes):
                violation = combined_complexity(fn, graph, config)
                if violation is not None:
                    result.append((path, violation))
    if config.check_n_plus_one:
        hints = {module.index.root.scope.filename: module.sql for module in modules if module.sql is not None}
        comments = {module.index.root.scope.filename: module.suppressions or {} for module in modules}

        def changed(fn, site, origin, edges):
            return changes is None or any(
                unit.scope.filename in changes for unit in (fn, origin.function, *(edge.target for edge in edges))
            )

        result.extend(sql_violations(
            graph, hints, config.lang, resolver.is_scheduled, changed,
            lambda path, line: suppressed("CG012", line, comments[path]),
        ))
    return result


@dataclass(frozen=True)
class PathChoice:
    peak: Peak
    depth: int
    loop_line: int
    severity: str


def select_path(
    fn: Callable, edge: Edge, peaks: Peaks, confirmed: Peaks | None, config: Config,
    changes: Changes | None, excluded: PathChoice | None = None,
) -> PathChoice | None:
    site, target = edge.site, edge.target
    maximum, warning = config.max_loop_depth, config.warn_loop_depth
    pending = changes is not None and not (callable_changed(fn, changes) or edge_changed(edge, changes))
    if confirmed is not None and site.confirmed_depth and edge in confirmed.graph[fn] and maximum > 0:
        proven = (
            confirmed.alternative(fn, excluded.peak, pending) if excluded is not None and excluded.severity == "error"
            else confirmed.deepest(fn, target, needs_change=pending)
        )
        depth = site.confirmed_depth + proven.depth
        if proven.depth and depth > maximum:
            return PathChoice(proven, depth, site.confirmed_loop_line, "error")
    peak = peaks.deepest(fn, target, needs_change=pending) if excluded is None else peaks.alternative(fn, excluded.peak, pending)
    depth = site.depth + peak.depth
    if peak.depth and (0 < maximum < depth or 0 < warning <= depth):
        return PathChoice(peak, depth, site.loop_line, "warning")
    return None


def nested_calls(
    fn: Callable, graph: Graph, peaks: Peaks, confirmed: Peaks | None,
    reviews: dict[int, tuple[int, str, int]], accepted: dict[int, AcceptedCall],
    config: Config, cwd: Path, changes: Changes | None = None,
) -> Iterator[Violation]:
    used_reviews = set()
    used_acceptances = set()
    for edge in graph[fn]:
        site, target = edge.site, edge.target
        if not site.depth:
            continue
        choice = select_path(fn, edge, peaks, confirmed, config, changes)
        if choice is None:
            continue
        name = ".".join(site.target) if isinstance(site.target, tuple) else target.name
        token = route_token(fn, edge, choice, cwd) if choice.depth >= 3 else None
        acceptance = accepted.get(site.line - 1)
        if (
            acceptance is not None and site.line not in used_acceptances and acceptance.column <= site.column
            and acceptance.name == name and acceptance.depth == choice.depth and acceptance.path_token == token
        ):
            used_acceptances.add(site.line)
            choice = select_path(fn, edge, peaks, confirmed, config, changes, excluded=choice)
            if choice is None:
                continue
            token = route_token(fn, edge, choice, cwd) if choice.depth >= 3 else None
        review = reviews.get(site.line - 1)
        if (
            choice.severity == "warning" and review is not None and site.line not in used_reviews
            and review[0] <= site.column and review[1] == name and review[2] >= choice.depth
        ):
            used_reviews.add(site.line)
            continue
        path = list(choice.peak.functions())
        chain = describe_chain(fn, choice.loop_line, path, config.lang, proven=choice.severity == "error",
                               endpoint=terminal_loop(choice.peak))
        text = message(config.lang, "CG014", depth=choice.depth, chain=" → ".join(chain),
                       proven=choice.severity == "error")
        if token is not None:
            text += f" [path={token}]"
        yield Violation(
            "CG014", site.line, site.column + 1, text,
            name, choice.loop_line, choice.severity, choice.depth, tuple(chain), path_token=token,
        )


@lru_cache(maxsize=4096)
def relative_source(path: Path, cwd: Path) -> str:
    absolute = Path(os.path.abspath(path))
    name = absolute.relative_to(cwd).as_posix() if absolute.is_relative_to(cwd) else absolute.as_posix()
    return name.casefold() if os.name == "nt" else name


def route_token(fn: Callable, first: Edge, choice: PathChoice, cwd: Path) -> str:
    def unit(node: Callable) -> tuple[str, str]:
        return relative_source(node.scope.filename, cwd), node.qualified_name or node.name

    path = [(unit(fn),)]
    for edge in (first, *choice.peak.edges()):
        path.append((edge.site.identity, edge.site.loop_path, unit(edge.target)))
    endpoint = terminal_loop(choice.peak)
    canonical = json.dumps([1, path, endpoint.path if endpoint else (), choice.depth, choice.severity])
    return hashlib.blake2s(canonical.encode(), digest_size=10).hexdigest()


def terminal_loop(peak: Peak) -> LoopSite | None:
    while peak.tail is not None:
        peak = peak.tail
    return peak.endpoint


def touches(changes: Changes, path: Path, start: int, end: int) -> bool:
    if path not in changes:
        return False
    ranges = changes[path]
    return ranges is None or any(lo <= end and hi >= start for lo, hi in ranges)


def callable_changed(fn: Callable, changes: Changes) -> bool:
    return fn.parent is not None and touches(changes, fn.scope.filename, fn.line, fn.end_line)


def edge_changed(edge: Edge, changes: Changes) -> bool:
    site = edge.site
    return touches(changes, site.scope.filename, site.line, site.line) or any(
        touches(changes, path, line, line) for path, line in edge.imports
    )


def describe_chain(
    caller: Callable, loop_line: int, path: list[Callable], lang: str, *,
    proven: bool, endpoint: LoopSite | None = None,
) -> list[str]:
    word = "Цикл" if lang == "ru" else "Loop"
    start = f"{word} {caller.scope.filename.as_posix()}:{loop_line}"
    last = path[-1]
    end_line = endpoint.line if endpoint is not None else (last.confirmed_loop_line if proven else last.loop_line)
    end = f"{word} {last.scope.filename.as_posix()}:{end_line}"
    return [start, *(f"{fn.name}()" for fn in path), end]


def recursive_functions(graph: Graph) -> set[Callable]:
    """Найти циклические компоненты без рекурсии самого анализатора."""
    predecessors = {fn: [] for fn in graph}
    for fn, edges in graph.items():
        for edge in edges:
            predecessors[edge.target].append(fn)
    visited = set()
    finished = []
    for fn in graph:
        if fn in visited:
            continue
        visited.add(fn)
        stack = [(fn, iter(graph[fn]))]
        while stack:
            current, edges = stack[-1]
            edge = next(edges, None)
            if edge is None:
                finished.append(current)
                stack.pop()
            elif edge.target not in visited:
                visited.add(edge.target)
                stack.append((edge.target, iter(graph[edge.target])))
    visited.clear()
    result = set()
    for fn in reversed(finished):
        if fn in visited:
            continue
        component = {fn}
        stack = [fn]
        visited.add(fn)
        while stack:
            current = stack.pop()
            for parent in predecessors[current]:
                if parent not in visited:
                    visited.add(parent)
                    component.add(parent)
                    stack.append(parent)
        if len(component) > 1 or fn in predecessors[fn]:
            result.update(component)
    return result


def combined_complexity(fn: Callable, graph: Graph, config: Config) -> Violation | None:
    visited = {fn}
    stack = [edge.target for edge in graph[fn] if within(edge.target, fn)]
    contributors = []
    while stack:
        target = stack.pop()
        if target in visited:
            continue
        visited.add(target)
        if target.complexity > 1:
            contributors.append(target)
        stack.extend(edge.target for edge in graph[target] if edge.target not in visited and within(edge.target, fn))
    combined = fn.complexity + sum(target.complexity - 1 for target in contributors)
    if not contributors or combined <= config.max_combined_complexity:
        return None
    names = Counter(target.name for target in contributors)
    details = [
        f"{target.name}{':' + str(target.line) if names[target.name] > 1 else ''} +{target.complexity - 1}"
        for target in sorted(contributors, key=lambda target: (target.line, target.column))
    ]
    return Violation(
        "CG015", fn.line, fn.column + 1,
        message(config.lang, "CG015", name=fn.name, local=fn.complexity, combined=combined,
                limit=config.max_combined_complexity, contributions=", ".join(details)),
        fn.name, severity="error" if config.block_combined_complexity else "warning",
    )


def within(candidate: Callable, owner: Callable) -> bool:
    ancestor = candidate.parent
    while ancestor is not None:
        if ancestor is owner:
            return True
        ancestor = ancestor.parent
    return False
