"""Связывание объявлений и проверки сложности по цепочкам вызовов."""

from collections import Counter
from dataclasses import dataclass
import os
from pathlib import Path
from typing import Iterator

from ._call_index import AWAIT, CONSUME, Alias, Binding, Callable, Callsite, Imported, Index, Name, Receiver, Scope, TaskGroup
from ._diagnostics import Violation, message
from .config import Config


@dataclass(frozen=True)
class Module:
    index: Index
    reviews: dict[int, tuple[int, str, int]]


@dataclass(frozen=True)
class Target:
    value: Callable | Scope
    stored: bool = False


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

    def call(self, site: Callsite) -> Callable | None:
        use = site.use
        if site.guards and any(binding(scope, name) is not None for scope, name in site.guards):
            use = 0
        if site.scheduled is not None and self.is_scheduled(site):
            use = AWAIT
        target = (
            Target(site.target) if isinstance(site.target, Callable)
            else self.resolve(site.scope, site.target, visible_until=site.line)
        )
        if target is None or not isinstance(target.value, Callable) or target.stored != site.from_object:
            return None
        fn = target.value
        if fn.generator:
            return fn if use == CONSUME else None
        if fn.asynchronous:
            return fn if use == AWAIT else None
        return fn if not target.stored else None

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
        value = item.value
        tail = tuple(rest)
        if isinstance(value, Imported):
            return self.imported(owner, value, tail, seen) if self.imports else None
        if isinstance(value, Alias):
            target = self.resolve(owner, (*value.target, *tail), seen, item.line)
            if value.object_call and target is not None:
                return Target(target.value, stored=True) if not tail else None
            return target
        if isinstance(value, Receiver):
            if not tail or path in owner.mutated_members:
                return None
            return self.resolve(value.members, tail, seen, members=True)
        if isinstance(value, Scope):
            if not tail:
                return Target(value)
            if path in owner.mutated_members:
                return None
            return self.resolve(value, tail, seen, members=True)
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


Edge = tuple[Callsite, Callable]
Graph = dict[Callable, list[Edge]]


@dataclass(frozen=True)
class Peak:
    depth: int
    current: Callable
    tail: "Peak | None" = None

    def functions(self) -> Iterator[Callable]:
        path = self
        while path is not None:
            yield path.current
            path = path.tail


@dataclass
class Search:
    current: Callable
    edges: Iterator[Edge]
    peak: Peak
    blocked: bool = False


class Peaks:
    """Сохранить глубину ациклических хвостов и оборвать повтор узла в пути."""

    def __init__(self, graph: Graph) -> None:
        self.graph = graph
        self.cache: dict[Callable, Peak] = {}

    def start(self, fn: Callable) -> Search:
        return Search(fn, iter(self.graph[fn]), Peak(fn.loop_depth, fn))

    def deepest(self, caller: Callable, target: Callable) -> Peak:
        if target is caller:
            return Peak(0, target)
        if target in self.cache:
            return self.cache[target]
        stack = [(None, self.start(target))]
        active = {caller, target}
        while stack:
            incoming, step = stack[-1]
            item = next(step.edges, None)
            if item is not None:
                edge, child = item
                if child in active:
                    step.blocked = True
                elif child in self.cache:
                    self.extend(step, edge, self.cache[child])
                else:
                    active.add(child)
                    stack.append((edge, self.start(child)))
                continue
            stack.pop()
            active.remove(step.current)
            if not step.blocked:
                self.cache[step.current] = step.peak
            if not stack:
                return step.peak
            parent = stack[-1][1]
            parent.blocked |= step.blocked
            self.extend(parent, incoming, step.peak)
        raise AssertionError("Search starts with a target")

    @staticmethod
    def extend(parent: Search, edge: Callsite, child: Peak) -> None:
        if child.depth and (depth := edge.depth + child.depth) > parent.peak.depth:
            parent.peak = Peak(depth, parent.current, child)


def graph_violations(modules: list[Module], config: Config) -> list[tuple[Path, Violation]]:
    resolver = Resolver(modules, imports=config.call_loops == "project")
    functions = [fn for module in modules for fn in module.index.functions]
    for fn in functions:
        for path in fn.scope.mutated_members:
            if len(path) == 2 and (target := resolver.resolve(fn.scope, path[:1])) is not None:
                if isinstance(target.value, Scope):
                    target.value.bind(path[1])
    graph = {
        fn: [(site, target) for site in fn.calls if (target := resolver.call(site)) is not None]
        for fn in functions
    }
    peaks = Peaks(graph)
    result = []
    for module in modules:
        for fn in module.index.functions:
            path = fn.scope.filename
            if config.call_loops != "off":
                result.extend((path, v) for v in nested_calls(fn, graph, peaks, module.reviews, config))
            if config.max_combined_complexity > 0 and fn.parent is not None:
                violation = combined_complexity(fn, graph, config)
                if violation is not None:
                    result.append((path, violation))
    return result


def nested_calls(
    fn: Callable, graph: Graph, peaks: Peaks, reviews: dict[int, tuple[int, str, int]], config: Config,
) -> Iterator[Violation]:
    maximum, warning = config.max_loop_depth, config.warn_loop_depth
    used_reviews = set()
    for site, target in graph[fn]:
        if not site.depth:
            continue
        peak = peaks.deepest(fn, target)
        depth = site.depth + peak.depth
        if not peak.depth or not (0 < maximum < depth or 0 < warning <= depth):
            continue
        # The spelling at the call site stays stable when an imported function is renamed.
        name = ".".join(site.target) if isinstance(site.target, tuple) else target.name
        review = reviews.get(site.line - 1)
        if (
            review is not None and site.line not in used_reviews
            and review[0] <= site.column and review[1] == name and review[2] >= depth
        ):
            used_reviews.add(site.line)
            continue
        chain = describe_chain(fn, site, list(peak.functions()), config.lang)
        yield Violation(
            "CG014", site.line, site.column + 1,
            message(config.lang, "CG014", depth=depth, chain=" → ".join(chain)),
            name, site.loop_line, "warning", depth, tuple(chain),
        )


def describe_chain(caller: Callable, site: Callsite, path: list[Callable], lang: str) -> list[str]:
    word = "Цикл" if lang == "ru" else "Loop"
    start = f"{word} {caller.scope.filename.as_posix()}:{site.loop_line}"
    last = path[-1]
    end = f"{word} {last.scope.filename.as_posix()}:{last.loop_line}"
    return [start, *(f"{fn.name}()" for fn in path), end]


def combined_complexity(fn: Callable, graph: Graph, config: Config) -> Violation | None:
    visited = {fn}
    stack = [target for _, target in graph[fn] if within(target, fn)]
    contributors = []
    while stack:
        target = stack.pop()
        if target in visited:
            continue
        visited.add(target)
        if target.complexity > 1:
            contributors.append(target)
        stack.extend(child for _, child in graph[target] if child not in visited and within(child, fn))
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
        fn.name, severity="warning",
    )


def within(candidate: Callable, owner: Callable) -> bool:
    ancestor = candidate.parent
    while ancestor is not None:
        if ancestor is owner:
            return True
        ancestor = ancestor.parent
    return False
