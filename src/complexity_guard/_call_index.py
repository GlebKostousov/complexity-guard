"""Статическая сводка определений, областей и мест вызова одного файла."""

import ast
from collections import Counter
import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from ._metrics import Function, declaration_expressions, function_metrics

NORMAL, AWAIT, CONSUME = range(3)
_CONSUMERS = {"list", "tuple", "set", "frozenset", "dict", "next", "sorted", "sum", "min", "max", "any", "all"}
Name = tuple[str, ...]


def path_of(expr: ast.AST) -> Name:
    parts = []
    while isinstance(expr, ast.Attribute):
        parts.append(expr.attr)
        expr = expr.value
    if isinstance(expr, ast.Name):
        return (expr.id, *reversed(parts))
    return ()


@dataclass(frozen=True)
class Imported:
    path: Name
    level: int = 0


@dataclass(frozen=True)
class Repository:
    target: Name


@dataclass(frozen=True)
class Alias:
    target: Name
    object_call: bool = False


@dataclass(eq=False)
class Scope:
    parent: "Scope | None"
    filename: Path
    bindings: dict[str, "Binding"] = field(default_factory=dict)
    external: set[str] = field(default_factory=set)
    mutated_members: set[Name] = field(default_factory=set)
    comprehension: bool = False
    conditional: bool = False

    def bind(self, name: str, value: object = None, line: int = 0) -> None:
        self.bindings[name] = Binding(value, line, not self.conditional) if name not in self.bindings else Binding(None, line)


@dataclass(frozen=True)
class Binding:
    value: object
    line: int
    certain: bool = True


@dataclass(frozen=True)
class TaskGroup:
    constructor: Name
    first_line: int
    last_line: int


@dataclass(frozen=True)
class Scheduled:
    target: Name
    argument: int | str


@dataclass(frozen=True)
class Receiver:
    members: Scope


@dataclass(frozen=True)
class LoopSite:
    line: int
    path: tuple[str, ...]
    confirmed_depth: int


@dataclass(eq=False)
class Callable:
    name: str
    line: int
    column: int
    scope: Scope
    parent: "Callable | None" = None
    asynchronous: bool = False
    generator: bool = False
    complexity: int = 1
    loop_depth: int = 0
    loop_line: int = 0
    calls: list["Callsite"] = field(default_factory=list)
    confirmed_depth: int = 0
    confirmed_loop_line: int = 0
    end_line: int = 0
    parameters: tuple[str, ...] = ()
    positionals: tuple[str, ...] = ()
    classmethod: bool = False
    staticmethod: bool = False
    qualified_name: str = ""
    loops: list[LoopSite] = field(default_factory=list)


@dataclass(frozen=True)
class Callsite:
    target: Name | Callable | Repository
    scope: Scope
    line: int
    column: int
    depth: int
    loop_line: int | None
    use: int = NORMAL
    from_object: bool = False
    guards: tuple[tuple[Scope, str], ...] = ()
    scheduled: Scheduled | None = None
    confirmed_depth: int = 0
    confirmed_loop_line: int | None = None
    certain: bool = True
    identity: str = ""
    loop_path: tuple[str, ...] = ()


class Index(ast.NodeVisitor):
    """Сохранить граф без AST, исполнения и загрузки импортов."""

    def __init__(
        self, path: Path, tree: ast.Module, combined: bool, scan_asyncio: bool = False,
        repositories: dict[tuple[int, int], Name] | None = None,
        track_loop_paths: bool = False,
    ) -> None:
        self.scope = Scope(None, path)
        self.root = self.current = Callable("<module>", 1, 0, self.scope)
        self.functions = [self.root]
        self.track_loop_paths = track_loop_paths
        self.namespace = ()
        self.loop_path = ()
        self.identities: Counter[str] = Counter()
        self.imports: list[Imported] = []
        self.depth = 0
        self.outer_loop: int | None = None
        self.confirmed_depth = 0
        self.confirmed_outer: int | None = None
        self.guards: tuple[tuple[Scope, str], ...] = ()
        self.combined = combined
        self.scheduler_names = {
            name.asname or name.name for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "asyncio"
            for name in node.names if name.name in {"gather", "create_task"}
        } if scan_asyncio else set()
        self.scan_asyncio = scan_asyncio
        self.repositories = repositories or {}
        self.visit(tree)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.scope.bind(node.id, line=node.lineno)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)) and (name := path_of(node)):
            self.scope.mutated_members.add(name)
        self.generic_visit(node)

    def visit_Global(self, node: ast.Global) -> None:
        self.scope.external.update(node.names)

    visit_Nonlocal = visit_Global

    def visit_Import(self, node: ast.Import) -> None:
        for name in node.names:
            parts = tuple(name.name.split("."))
            self.imports.append(Imported(parts))
            self.scope.bind(name.asname or parts[0], Imported(parts if name.asname else parts[:1]), node.lineno)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = tuple(node.module.split(".")) if node.module else ()
        for name in node.names:
            ref = Imported((*module, name.name), node.level)
            self.imports.append(ref)
            self.scope.bind(name.asname or name.name, ref, node.lineno)

    def visit_Assign(self, node: ast.Assign) -> None:
        value = self.assignment_value(node.value)
        for target in node.targets:
            self.assign(target, value)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self.assign(node.target, self.assignment_value(node.value))

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        scope = self.scope
        while scope.comprehension:
            scope = scope.parent
        scope.bind(node.target.id, line=node.lineno)

    def assignment_value(self, value: ast.expr) -> Alias | Callable | Repository | None:
        if isinstance(value, ast.Lambda):
            return self.function(value)
        self.visit(value)
        if isinstance(value, ast.Call) and (name := path_of(value.func)):
            if factory := self.repositories.get((value.lineno, value.col_offset)):
                return Repository(factory)
            return Alias(name, object_call=True)
        return Alias(name) if (name := path_of(value)) else None

    def assign(self, target: ast.expr, value: object) -> None:
        if isinstance(target, ast.Name):
            self.scope.bind(target.id, value, target.lineno)
        else:
            self.visit(target)

    def visit_alternative(self, children: list[ast.AST]) -> None:
        previous = self.scope.conditional
        self.scope.conditional = True
        for child in children:
            self.visit(child)
        self.scope.conditional = previous

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        self.visit_alternative([*node.body, *node.orelse])

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.visit(node.test)
        self.visit_alternative([node.body, node.orelse])

    def visit_Try(self, node: ast.Try) -> None:
        # Import fallbacks and declarations in exception paths are conditional.
        self.visit_alternative([*node.body, *node.handlers, *node.orelse])
        for child in node.finalbody:
            self.visit(child)

    visit_TryStar = visit_Try

    def visit_Match(self, node: ast.Match) -> None:
        self.visit(node.subject)
        self.visit_alternative(node.cases)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name is not None:
            self.scope.bind(node.name, line=node.lineno)
        self.generic_visit(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name is not None:
            self.scope.bind(node.name, line=node.lineno)
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest is not None:
            self.scope.bind(node.rest, line=node.lineno)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for expr in [*node.decorator_list, *node.bases, *node.keywords]:
            self.visit(expr)
        scope = self.scope
        namespace = self.namespace
        self.namespace = (*namespace, node.name)
        members = Scope(scope, scope.filename, conditional=scope.conditional)
        scope.bind(node.name, members if not node.decorator_list else None, node.lineno)
        self.scope = members
        for statement in node.body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.declare(statement, members)
            else:
                self.visit(statement)
        self.scope = scope
        self.namespace = namespace

    def declare(self, node: ast.FunctionDef | ast.AsyncFunctionDef, members: Scope | None = None) -> None:
        function = self.function(node, members)
        known = not node.decorator_list or (
            members is not None and len(node.decorator_list) == 1
            and path_of(node.decorator_list[0]) in {("staticmethod",), ("classmethod",)}
        )
        self.scope.bind(node.name, function if known else None, node.lineno)

    visit_FunctionDef = visit_AsyncFunctionDef = declare

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.function(node)

    def function(self, node: Function, members: Scope | None = None) -> Callable:
        for expr in declaration_expressions(node):
            self.visit(expr)
        previous = self.scope, self.current, self.depth, self.outer_loop, self.guards
        confirmed = self.confirmed_depth, self.confirmed_outer
        identity = self.namespace, self.loop_path, self.identities
        parent = self.scope if members is None else members.parent
        self.scope = Scope(parent, self.scope.filename)
        name = "<lambda>" if isinstance(node, ast.Lambda) else node.name
        function = self.current = Callable(
            name, node.lineno, node.col_offset, self.scope, previous[1], isinstance(node, ast.AsyncFunctionDef),
        )
        self.functions.append(function)
        self.namespace = (*self.namespace, name)
        function.qualified_name = ".".join(self.namespace)
        if isinstance(node, ast.Lambda) and self.track_loop_paths:
            function.qualified_name += self.identity("lambda", ast.dump(node, include_attributes=False))
        self.loop_path, self.identities = (), Counter()
        positional = [*node.args.posonlyargs, *node.args.args]
        arguments = [*positional, *node.args.kwonlyargs]
        arguments.extend(arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None)
        function.end_line = node.end_lineno
        function.positionals = tuple(arg.arg for arg in positional)
        function.parameters = tuple(arg.arg for arg in arguments)
        function.classmethod = not isinstance(node, ast.Lambda) and any(
            path_of(decorator) == ("classmethod",) for decorator in node.decorator_list
        )
        static = function.staticmethod = not isinstance(node, ast.Lambda) and any(
            path_of(decorator) == ("staticmethod",) for decorator in node.decorator_list
        )
        for arg in arguments:
            receiver = (
                Receiver(members) if members is not None and not static and positional
                and arg is positional[0] and arg.arg in {"self", "cls"} else None
            )
            self.scope.bind(arg.arg, receiver, arg.lineno)
        if self.combined:
            function.complexity = function_metrics(node)[0]
        self.depth, self.outer_loop, self.guards = 0, None, ()
        self.confirmed_depth, self.confirmed_outer = 0, None
        for child in [node.body] if isinstance(node, ast.Lambda) else node.body:
            self.visit(child)
        if members is not None and not static and positional and positional[0].arg in {"self", "cls"}:
            receiver = positional[0].arg
            for name in self.scope.mutated_members:
                if len(name) == 2 and name[0] == receiver:
                    members.bind(name[1])
        self.scope, self.current, self.depth, self.outer_loop, self.guards = previous
        self.confirmed_depth, self.confirmed_outer = confirmed
        self.namespace, self.loop_path, self.identities = identity
        return function

    def visit_For(self, node: ast.For) -> None:
        self.expression(node.iter, CONSUME)
        self.visit(node.target)
        self.loop(node)

    visit_AsyncFor = visit_For

    def visit_While(self, node: ast.While) -> None:
        self.loop(node, node.test)

    def loop(self, node: ast.For | ast.AsyncFor | ast.While, test: ast.expr | None = None) -> None:
        previous = self.outer_loop
        loop_path = self.loop_path
        confirmed = self.confirmed_depth, self.confirmed_outer
        self.depth += 1
        self.outer_loop = self.outer_loop or node.lineno
        if self.depth > self.current.loop_depth:
            self.current.loop_depth, self.current.loop_line = self.depth, node.lineno
        permanent = isinstance(node, ast.While) and isinstance(node.test, ast.Constant) and node.test.value is True
        counts = not permanent and not self.scope.conditional
        if counts:
            self.confirmed_depth += 1
            self.confirmed_outer = self.confirmed_outer or node.lineno
            if self.confirmed_depth > self.current.confirmed_depth:
                self.current.confirmed_depth = self.confirmed_depth
                self.current.confirmed_loop_line = node.lineno
        if self.track_loop_paths:
            expressions = [node.test] if isinstance(node, ast.While) else [node.target, node.iter]
            signature = type(node).__name__ + "".join(ast.dump(expr, include_attributes=False) for expr in expressions)
            self.loop_path = (*loop_path, self.identity("loop", signature))
            self.current.loops.append(LoopSite(node.lineno, self.loop_path, self.confirmed_depth if counts else 0))
        if test is not None:
            self.visit(test)
        for statement in node.body:
            self.visit(statement)
        self.depth -= 1
        self.outer_loop = previous
        self.loop_path = loop_path
        self.confirmed_depth, self.confirmed_outer = confirmed
        self.visit_alternative(node.orelse)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        for item in node.items:
            context, target = item.context_expr, item.optional_vars
            self.visit(context)
            if target is None:
                continue
            if self.scan_asyncio and isinstance(target, ast.Name) and isinstance(context, ast.Call):
                if constructor := path_of(context.func):
                    self.assign(target, TaskGroup(constructor, node.body[0].lineno, node.end_lineno))
                    continue
            self.visit(target)
        for statement in node.body:
            self.visit(statement)

    def visit_Await(self, node: ast.Await) -> None:
        self.expression(node.value, AWAIT)

    def visit_Yield(self, node: ast.Yield) -> None:
        self.current.generator = True
        self.generic_visit(node)

    def visit_YieldFrom(self, node: ast.YieldFrom) -> None:
        self.current.generator = True
        self.expression(node.value, CONSUME)

    def visit_Call(self, node: ast.Call) -> None:
        self.call(node)

    def call(self, node: ast.Call, use: int = NORMAL, scheduled: Scheduled | None = None) -> None:
        if isinstance(node.func, ast.Lambda):
            target = self.function(node.func)
        else:
            target = path_of(node.func)
            if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Call):
                receiver = node.func.value
                if factory := self.repositories.get((receiver.lineno, receiver.col_offset)):
                    target = Repository((*factory, node.func.attr))
            self.visit(node.func)
        if target:
            self.record(node, target, use, scheduled=scheduled)
        name = target[0] if isinstance(target, tuple) and len(target) == 1 else ""
        scheduler = (
            target if self.scan_asyncio and isinstance(target, tuple) and target
            and (name in self.scheduler_names or target[-1] in {"gather", "create_task"})
            else ()
        )
        consumer = name in _CONSUMERS and not (name in {"min", "max"} and len(node.args) != 1)
        for position, arg in enumerate(node.args):
            previous = self.guards
            consumes = consumer and position == 0
            if consumes:
                self.guards = (*previous, (self.scope, name))
            self.expression(arg, CONSUME if consumes else NORMAL, Scheduled(scheduler, position) if scheduler else None)
            self.guards = previous
        for keyword in node.keywords:
            scheduled_arg = Scheduled(scheduler, "coro") if scheduler and keyword.arg == "coro" else None
            self.expression(keyword.value, NORMAL, scheduled_arg)

    def expression(self, node: ast.AST, use: int, scheduled: Scheduled | None = None) -> None:
        if isinstance(node, ast.Call):
            self.call(node, use, scheduled)
        elif isinstance(node, ast.GeneratorExp):
            self.comprehension(node, eager=use == CONSUME)
        elif (use != NORMAL or scheduled is not None) and (name := path_of(node)):
            self.record(node, name, use, from_object=True, scheduled=scheduled)
        else:
            self.visit(node)

    def identity(self, category: str, signature: str) -> str:
        value = hashlib.blake2s(f"{category}:{signature}".encode(), digest_size=10).hexdigest()
        self.identities[value] += 1
        return f"{value}:{self.identities[value]}"

    def record(
        self, node: ast.AST, target: Name | Callable | Repository, use: int,
        from_object: bool = False, scheduled: Scheduled | None = None,
    ) -> None:
        identity = self.identity("call", ast.dump(node, include_attributes=False)) if self.track_loop_paths else ""
        self.current.calls.append(Callsite(
            target, self.scope, node.lineno, node.col_offset, self.depth, self.outer_loop,
            use, from_object, self.guards if use != NORMAL else (), scheduled,
            self.confirmed_depth, self.confirmed_outer, not self.scope.conditional,
            identity, self.loop_path,
        ))

    def comprehension(self, node: ast.AST, eager: bool = True) -> None:
        self.expression(node.generators[0].iter, CONSUME if eager else NORMAL)
        if not eager:
            return
        scope = self.scope
        self.scope = Scope(scope, scope.filename, comprehension=True, conditional=scope.conditional)
        for index, generator in enumerate(node.generators):
            if index:
                self.expression(generator.iter, CONSUME)
            self.visit(generator.target)
            for condition in generator.ifs:
                self.visit(condition)
        for value in (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,):
            self.visit(value)
        self.scope = scope

    visit_ListComp = visit_SetComp = visit_DictComp = comprehension

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self.comprehension(node, eager=False)
