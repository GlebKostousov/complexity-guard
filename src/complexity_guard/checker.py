"""Проверки структуры и повторных операций в Python-коде."""

import ast
from pathlib import Path
import re

from ._call_analysis import Module, graph_violations
from ._call_index import Index
from ._diagnostics import Violation, display, message, parse_comments, suppressed
from ._facts import COMPREHENSIONS, FUNCTIONS, GROWTH, SMALL, child_collection_root, loaded_names, simple_path, target_names
from ._flow import FlowVisitor, Repeat
from ._metrics import Function, function_metrics
from ._runtime import check_call as check_runtime_call
from ._sql_reads import SqlFacts
from ._values import reference
from .config import Config


_SEQUENCE = {"list", "tuple", "deque", "sequence"}
_REPETITION = re.compile(r"\b(?:for|while)\b")


def valid_positional(node: ast.Call, minimum: int, maximum: int) -> bool:
    return not node.keywords and minimum <= len(node.args) <= maximum and not any(
        isinstance(arg, ast.Starred) for arg in node.args
    )


class ComplexityChecker(FlowVisitor):
    """Находить нарушения по локальным фактам и стеку повторений."""

    def __init__(
        self, config: Config, suppressions: dict[int, set[str]],
        reviewed_loops: dict[int, int] | None = None,
    ) -> None:
        super().__init__(track_iterations=config.check_n_plus_one or config.check_runtime_costs)
        self.config = config
        self.sql = SqlFacts() if config.check_n_plus_one else None
        self.suppressions = suppressions
        self.reviewed_loops = reviewed_loops or {}
        self.used_loop_reviews: set[int] = set()
        self.violations: list[Violation] = []
        self._covered: set[ast.AST] = set()
        self.directly_awaited: ast.AST | None = None

    def report(
        self, code: str, node: ast.AST, symbol: str, loop: Repeat | None = None,
        severity: str = "error", header: list[int] | None = None, **data: object,
    ) -> None:
        if code != "CG013" and suppressed(code, node.lineno, self.suppressions, header):
            return
        if "CG005" <= code <= "CG012" and self.config.warn_only_performance:
            severity = "warning"
        loop_line = loop.line if loop is not None else None
        self.violations.append(Violation(
            code, node.lineno, node.col_offset + 1,
            message(self.config.lang, code, loop_line, **data), symbol, loop_line, severity,
        ))

    def outer_repeat(self) -> Repeat | None:
        return next((repeat for repeat in self.repeats if not repeat.small), None)

    def stable_repeat(
        self, names: set[str], *, skip_sorts: bool = False, key_names: set[str] | None = None
    ) -> Repeat | None:
        """Найти внешний цикл, перед которым эти данные уже доступны."""
        result = None
        for repeat in reversed(self.repeats):
            if names & repeat.changes:
                break
            if (names if not skip_sorts else key_names or set()) & repeat.sorts:
                break
            if not repeat.small:
                result = repeat
        return result

    def on_explicit_repeat(self, node: ast.AST) -> None:
        limit = self.config.max_loop_depth
        warning_depth = self.config.warn_loop_depth
        if limit <= 0 and warning_depth <= 0:
            return
        explicit = [repeat for repeat in self.repeats if not repeat.comprehension]
        depth = len(explicit)
        if 0 < limit < depth:
            self.report("CG001", node, "<loop>", depth=depth, limit=limit)
        elif depth == warning_depth:
            if self.reviewed_loops.get(node.lineno - 1) == node.col_offset:
                self.used_loop_reviews.add(node.lineno - 1)
            else:
                self.report("CG013", node, "<loop>", explicit[0], "warning", depth=depth)

    def report_stale_loop_reviews(self) -> None:
        for line in self.reviewed_loops.keys() - self.used_loop_reviews:
            column = self.reviewed_loops[line] + 1
            self.violations.append(Violation(
                "CG022", line, column, message(self.config.lang, "CG022", target="reviewed-loop"),
                "reviewed-loop", severity="warning",
            ))

    def on_function(self, node: Function) -> None:
        if max(self.config.max_complexity, self.config.max_branches, self.config.max_returns) <= 0:
            return
        complexity, branches, returns = function_metrics(node)
        header = []
        name = "<lambda>"
        metrics = [("CG002", "complexity", complexity, self.config.max_complexity)]
        if not isinstance(node, ast.Lambda):
            name = node.name
            header = [deco.lineno for deco in node.decorator_list] + list(range(node.lineno, node.body[0].lineno))
            metrics.extend([
                ("CG003", "branches", branches, self.config.max_branches),
                ("CG004", "returns", returns, self.config.max_returns),
            ])
        for code, field, value, limit in metrics:
            if 0 < limit < value:
                self.report(code, node, name, header=header, name=name, limit=limit, **{field: value})

    def on_comprehension_repeat(self, node: ast.AST, repeat: Repeat) -> None:
        limit = self.config.max_comprehension_depth
        if limit <= 0 or node in self._covered:
            return
        previous = [outer for outer in self.repeats[:-1] if outer.comprehension]
        if not previous:
            return
        root = child_collection_root(repeat.source)
        for outer in reversed(previous):
            if root in outer.targets:
                repeat.parent = outer.parent or outer.node
                return
        independent = [outer for outer in previous if not outer.small and outer.parent is None]
        if not repeat.small and len(independent) >= limit:
            self.report(
                "CG008", node, "<comprehension>", independent[0], "warning",
                depth=len(independent) + 1, limit=limit,
            )
            self._covered.add(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        self.visit(node.left)
        for op, right in zip(node.ops, node.comparators):
            if self.repeats and isinstance(op, (ast.In, ast.NotIn)):
                if not self.check_rebuild(node, right) and self.config.check_linear_in_loop:
                    self.check_membership(node, op, right)
            self.visit(right)

    def check_membership(self, node: ast.Compare, op: ast.cmpop, target: ast.AST) -> None:
        loop = self.outer_repeat()
        fact = self.fact(target)
        if loop and fact.kind in _SEQUENCE and not is_small(fact.size):
            label = display(target)
            self.report(
                "CG005", node, label, loop, severity(fact.kind), target=label,
                operator="not in" if isinstance(op, ast.NotIn) else "in",
            )
            if isinstance(target, ast.ListComp):
                self._covered.add(target)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if self.repeats and isinstance(node.ctx, ast.Load):
            self.check_rebuild(node, node.value)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if self.sql is not None:
            self.sql.visit_call(self, node)
        if self.config.check_runtime_costs:
            check_runtime_call(self, node)
        if self.repeats:
            if isinstance(node.func, ast.Attribute):
                self.check_method_call(node)
            else:
                builtin = reference(node.func, self.facts)
                if builtin == "next":
                    self.check_next(node)
                elif builtin == "sorted" and len(node.args) == 1:
                    self.check_sort(node, node.args[0], in_place=False)
        self.generic_visit(node)
        if isinstance(node.func, ast.Attribute) and node.func.attr in GROWTH:
            self.forget_size(node.func.value)

    def visit_Await(self, node: ast.Await) -> None:
        previous = self.directly_awaited
        self.directly_awaited = node.value
        self.visit(node.value)
        self.directly_awaited = previous

    def check_method_call(self, node: ast.Call) -> None:
        func = node.func
        owner = func.value
        if func.attr == "get" and valid_positional(node, 1, 2) and self.check_rebuild(node, owner):
            return
        fact = self.fact(owner)
        if func.attr == "sort" and fact.kind == "list" and not node.args:
            self.check_sort(node, owner, in_place=True)
            return
        if not self.config.check_quadratic_methods or fact.kind not in _SEQUENCE or is_small(fact.size):
            return
        loop = self.outer_repeat()
        if loop and (method := self.linear_method(node, fact.kind)):
            label = display(owner)
            advice = method if method in {"index", "count", "remove"} else "end"
            self.report("CG006", node, method, loop, severity(fact.kind), method=method, target=label, advice=advice)

    def linear_method(self, node: ast.Call, kind: str) -> str:
        name = node.func.attr
        if name == "index" and valid_positional(node, 1, 3):
            return name
        if name == "count" and valid_positional(node, 1, 1):
            return name
        if name == "remove" and kind in {"list", "deque"} and valid_positional(node, 1, 1):
            return name
        if kind == "list" and name in {"pop", "insert"}:
            n_args = 1 if name == "pop" else 2
            if valid_positional(node, n_args, n_args) and self.fact(node.args[0]).integer == 0:
                return "pop(0)" if name == "pop" else "insert(0, ...)"
        return ""

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if self.config.check_string_concat and isinstance(node.op, ast.Add) and isinstance(node.target, ast.Name):
            name = node.target.id
            if self.fact(node.target).kind == "str":
                loop = next((repeat for repeat in self.repeats if not repeat.small and name in repeat.strings), None)
                if loop is not None:
                    self.report("CG007", node, name, loop, "warning", target=name)
        super().visit_AugAssign(node)

    def check_next(self, node: ast.Call) -> None:
        if not valid_positional(node, 1, 2) or not isinstance(node.args[0], ast.GeneratorExp):
            return
        gen = node.args[0]
        if len(gen.generators) != 1:
            return
        clause = gen.generators[0]
        if clause.is_async or not simple_path(clause.iter) or is_small(self.fact(clause.iter).size):
            return
        element_names = target_names(clause.target)
        for condition in clause.ifs:
            if not isinstance(condition, ast.Compare) or len(condition.ops) != 1 or not isinstance(condition.ops[0], ast.Eq):
                continue
            left, right = loaded_names(condition.left), loaded_names(condition.comparators[0])
            if not left & element_names:
                left, right = right, left
            if not left & element_names or right & element_names:
                continue
            loop = self.stable_repeat(loaded_names(clause.iter) | (left - element_names))
            if loop and right & set().union(*(repeat.targets for repeat in self.repeats)):
                label = display(clause.iter)
                self.report("CG009", node, label, loop, "warning", target=label)
                self._covered.add(gen)
                return

    def check_rebuild(self, node: ast.AST, target: ast.AST) -> bool:
        if isinstance(target, ast.Call) and reference(target.func, self.facts) in {"set", "dict"}:
            if not valid_positional(target, 1, 1):
                return False
            source = target.args[0]
        elif isinstance(target, (ast.SetComp, ast.DictComp)):
            source = target
        else:
            return False
        if is_small(self.fact(source).size):
            return False
        names = stable_source_names(source)
        if names is None or (loop := self.stable_repeat(names)) is None:
            return False
        label = display(target)
        self.report("CG010", node, label, loop, "warning", target=label)
        self._covered.add(target)
        return True

    def check_sort(self, node: ast.Call, source: ast.AST, in_place: bool) -> None:
        if not simple_path(source) or is_small(self.fact(source).size):
            return
        if any(kw.arg not in {"key", "reverse"} for kw in node.keywords):
            return
        key_names = set()
        for keyword in node.keywords:
            value = keyword.value
            if isinstance(value, ast.Lambda):
                args = value.args
                key_names.update(loaded_names(value.body) - {arg.arg for arg in [
                    *args.posonlyargs, *args.args, *args.kwonlyargs,
                    *([args.vararg] if args.vararg else []), *([args.kwarg] if args.kwarg else []),
                ]})
                for default in [*args.defaults, *(arg for arg in args.kw_defaults if arg is not None)]:
                    key_names.update(loaded_names(default))
            elif isinstance(value, (ast.Constant, ast.Name, ast.Attribute)):
                key_names.update(loaded_names(value))
            else:
                return
        loop = self.stable_repeat(loaded_names(source) | key_names, skip_sorts=in_place, key_names=key_names)
        if loop:
            label = display(node)
            self.report("CG011", node, label, loop, "warning", target=label)



def stable_source_names(node: ast.AST) -> set[str] | None:
    if simple_path(node):
        return loaded_names(node)
    if not isinstance(node, COMPREHENSIONS):
        return None
    names, locals_ = set(), set()
    for comp in node.generators:
        if comp.is_async or not simple_path(comp.iter):
            return None
        names.update(loaded_names(comp.iter) - locals_)
        locals_.update(target_names(comp.target))
        for condition in comp.ifs:
            names.update(loaded_names(condition) - locals_)
    for value in (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,):
        names.update(loaded_names(value) - locals_)
    return names


def is_small(size: int | None) -> bool:
    return size is not None and size <= SMALL


def severity(kind: str) -> str:
    return "warning" if kind == "sequence" else "error"


def _inspect(source: str, config: Config, filename: Path) -> tuple[list[Violation], Module | None]:
    suppressions, reviewed, reviewed_calls, accepted_calls = parse_comments(
        source, config.warn_loop_depth > 0, config.call_loops != "off",
    )
    try:
        tree = ast.parse(source, filename=str(filename))
    except SyntaxError as exc:
        line = exc.lineno or 1
        if suppressed("CG000", line, suppressions):
            return [], None
        return [Violation("CG000", line, (exc.offset or 0) + 1, f"SyntaxError: {exc.msg}", "<syntax>")], None
    checker = ComplexityChecker(config, suppressions, reviewed)
    if config.check_n_plus_one or config.check_runtime_costs or _REPETITION.search(source):
        checker.visit(tree)
    else:
        for node in ast.walk(tree):
            if isinstance(node, FUNCTIONS):
                checker.on_function(node)
    if config.check_runtime_costs and config.call_loops == "project":
        checker.report_stale_loop_reviews()
    module = None
    if config.call_loops != "off" or config.max_combined_complexity > 0 or checker.sql is not None:
        module = Module(
            Index(
                filename, tree, config.max_combined_complexity > 0, "asyncio" in source,
                checker.sql.repositories if checker.sql is not None else None,
                track_loop_paths=config.call_loops != "off",
            ),
            reviewed_calls, checker.sql, suppressions, accepted_calls,
        )
    return checker.violations, module


def _location(violation: Violation) -> tuple[int, int, str]:
    return violation.line, violation.column, violation.code


def check_source(source: str, config: Config | None = None, filename: str = "<string>") -> list[Violation]:
    """Проверить исходный код Python и вернуть отсортированные нарушения."""
    effective = config or Config()
    violations, module = _inspect(source, effective, Path(filename))
    if module is not None:
        violations.extend(violation for _, violation in graph_violations([module], effective))
    return sorted(violations, key=_location)


def check_file(file_path: Path | str, config: Config | None = None) -> list[Violation]:
    """Прочитать файл Python и проверить его содержимое."""
    return [violation for _, violation in check_files([Path(file_path)], config or Config())]


def check_files(files: list[Path], config: Config) -> list[tuple[Path, Violation]]:
    """Проверить переданные файлы и разрешить импорты в режиме project."""
    results: dict[Path, list[Violation]] = {}
    modules = []
    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as exc:
            results[path] = [Violation("CG000", 1, 1, f"Failed to read file: {exc}", "<file>")]
            continue
        violations, module = _inspect(source, config, path)
        results[path] = violations
        if module is not None:
            if config.call_loops == "project":
                modules.append(module)
            else:
                violations.extend(value for _, value in graph_violations([module], config))
    for path, violation in graph_violations(modules, config) if modules else ():
        results[path].append(violation)
    return [(path, value) for path in files for value in sorted(results[path], key=_location)]
