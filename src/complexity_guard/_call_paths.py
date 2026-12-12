"""Поиск явных циклов по конкретным маршрутам графа вызовов."""

from dataclasses import dataclass
import heapq
from itertools import count
from pathlib import Path
from typing import Iterator

from ._call_index import Callable, Callsite, LoopSite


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

    def ranked(
        self, caller: Callable, target: Callable, minimum: int, needs_change: bool,
    ) -> Iterator[Peak]:
        """Перебрать допустимые маршруты от большей глубины к меньшей."""
        initial = self.deepest(caller, target, needs_change=needs_change)
        if initial.depth < minimum:
            return

        sequence = count()
        queue: list[tuple[int, int, int, int, Branch | Peak]] = []

        def push(depth: int, value: Branch | Peak) -> None:
            unfinished = isinstance(value, Branch)
            steps = len(value.prefix) if unfinished else 0
            heapq.heappush(queue, (-depth, unfinished, -steps, next(sequence), value))

        push(initial.depth, Branch(target, frozenset({caller}), (), 0, needs_change))
        while queue:
            _, _, _, _, item = heapq.heappop(queue)
            if isinstance(item, Peak):
                yield item
                continue
            fn = item.current
            pending = self.remaining(fn, item.needs_change)
            if not pending:
                for loop in fn.loops:
                    depth = loop.confirmed_depth if self.confirmed else len(loop.path)
                    if depth and item.depth + depth >= minimum:
                        peak = Peak(depth, fn, endpoint=loop)
                        for parent, edge in reversed(item.prefix):
                            peak = self.prepend(parent, edge, peak)
                        push(peak.depth, peak)
            active = {*item.ancestors, fn}
            for edge in self.graph[fn]:
                child = edge.target
                if child in active:
                    continue
                child_pending = pending and not edge_changed(edge, self.changes)
                tail = self.deepest(fn, child, active, needs_change=child_pending)
                here = edge.site.confirmed_depth if self.confirmed else edge.site.depth
                depth = item.depth + here
                if tail.depth and depth + tail.depth >= minimum:
                    branch = Branch(child, frozenset(active), (*item.prefix, (fn, edge)), depth, child_pending)
                    push(depth + tail.depth, branch)


@dataclass(frozen=True)
class Branch:
    current: Callable
    ancestors: frozenset[Callable]
    prefix: tuple[tuple[Callable, Edge], ...]
    depth: int
    needs_change: bool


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
