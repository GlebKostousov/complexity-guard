"""Обход AST в порядке выполнения и учёт повторений."""

import ast
from dataclasses import dataclass, field, replace

from ._facts import SMALL, UNKNOWN, EffectIndex, Effects, Fact, join_facts, loaded_names, root_name, target_names
from ._metrics import Function
from ._values import annotation_kind, reference, value_fact


@dataclass
class Repeat:
    node: ast.AST
    small: bool
    targets: set[str] = field(default_factory=set)
    changes: set[str] = field(default_factory=set)
    sorts: set[str] = field(default_factory=set)
    strings: set[str] = field(default_factory=set)
    comprehension: bool = False
    source: ast.AST | None = None
    parent: ast.AST | None = None
    batched: bool = False
    bounded: bool = False

    @property
    def line(self) -> int:
        return self.node.lineno


class FlowVisitor(ast.NodeVisitor):
    """Передавать локальные факты вдоль блоков AST."""

    def __init__(self, track_iterations: bool = False) -> None:
        self.index = EffectIndex()
        self.track_iterations = track_iterations
        self.typed_fields: dict[ast.AST, dict[str, Fact]] = {}
        self.facts: dict[str, Fact] = {}
        self.repeats: list[Repeat] = []
        self.in_async_function = False

    def visit_Module(self, node: ast.Module) -> None:
        self.index.visit(node)
        self.visit_block(node.body)

    def visit_block(self, nodes: list[ast.AST]) -> None:
        for node in nodes:
            self.visit(node)

    def fact(self, node: ast.AST | None) -> Fact:
        return value_fact(node, self.facts)

    def assigned_fact(self, node: ast.AST) -> Fact:
        fact = self.fact(node)
        if not self.track_iterations or isinstance(node, ast.Name):
            return fact
        used = [self.facts.get(name, UNKNOWN) for name in loaded_names(node)]
        iterations = frozenset().union(*(value.iterations for value in used))
        parameters = frozenset().union(*(value.parameters for value in used))
        return replace(fact, iterations=iterations, parameters=parameters) if iterations or parameters else fact

    def bind(self, target: ast.AST, fact: Fact = UNKNOWN, value: ast.AST | None = None) -> None:
        if isinstance(target, (ast.List, ast.Tuple)) and isinstance(value, (ast.List, ast.Tuple)):
            if len(target.elts) == len(value.elts) and not any(
                isinstance(v, ast.Starred) for v in [*target.elts, *value.elts]
            ):
                entries = [(t, self.assigned_fact(v)) for t, v in zip(target.elts, value.elts)]
                for element, entry in entries:
                    self.bind(element, entry)
                return
        names = target_names(target)
        if names:
            self.facts.update(dict.fromkeys(names, fact if isinstance(target, ast.Name) else Fact(iterations=fact.iterations, parameters=fact.parameters)))
        else:
            self.visit(target)
            if self.track_iterations and isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                self.facts[f"{target.value.id}.{target.attr}"] = fact
            if isinstance(target, ast.Subscript) and (
                isinstance(target.slice, ast.Slice) or self.fact(target.value).kind == "dict"
            ):
                self.forget_size(target.value)

    def forget_size(self, node: ast.AST) -> None:
        name = root_name(node)
        fact = self.facts.get(name, UNKNOWN)
        if fact.origin is None:
            if fact.size is not None:
                self.facts[name] = replace(fact, size=None)
            return
        for alias, candidate in self.facts.items():
            if candidate.origin is fact.origin and candidate.size is not None:
                self.facts[alias] = replace(candidate, size=None)

    def visit_Assign(self, node: ast.Assign) -> None:
        self.visit(node.value)
        fact = self.assigned_fact(node.value)
        for target in node.targets:
            self.bind(target, fact, node.value)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is None:
            return
        self.visit(node.value)
        fact = self.assigned_fact(node.value)
        if not fact.kind:
            fact = replace(fact, kind=annotation_kind(node.annotation, self.facts), origin=node)
        self.bind(node.target, fact)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self.visit(node.target)
        self.visit(node.value)
        fact = self.fact(node.target)
        if fact.kind in {"list", "deque", "set", "dict"}:
            self.forget_size(node.target)
        elif fact.kind in {"str", "tuple"} and isinstance(node.op, (ast.Add, ast.Mult)):
            self.bind(node.target, Fact(fact.kind, origin=fact.origin))
        else:
            combined = self.assigned_fact(node.value)
            self.bind(node.target, Fact(
                iterations=fact.iterations | combined.iterations,
                parameters=fact.parameters | combined.parameters,
            ))

    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        self.visit(node.value)
        self.bind(node.target, self.assigned_fact(node.value))
        for repeat in self.repeats:
            if repeat.comprehension:
                repeat.changes.update(target_names(node.target))

    def visit_Delete(self, node: ast.Delete) -> None:
        for target in node.targets:
            self.bind(target)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.asname or alias.name.split(".")[0]
            self.facts[name] = Fact(reference=alias.name if alias.asname else name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            namespace = node.module if not node.level else ""
            self.facts[alias.asname or alias.name] = Fact(reference=f"{namespace}.{alias.name}")

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        self.visit_paths([node.body, node.orelse])

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.visit(node.test)
        self.visit_paths([[node.body], [node.orelse]])

    def visit_paths(self, paths: list[list[ast.AST]]) -> None:
        initial = self.facts
        endpoints = []
        for path in paths:
            self.facts = initial.copy()
            self.visit_block(path)
            endpoints.append(self.facts)
        self.merge(endpoints)

    def merge(self, endpoints: list[dict[str, Fact]]) -> None:
        self.facts = join_facts(endpoints)

    def visit_Try(self, node: ast.Try) -> None:
        self.visit_paths([[*node.body, *node.orelse], *([handler] for handler in node.handlers)])
        self.visit_block(node.finalbody)

    visit_TryStar = visit_Try

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.type is not None:
            self.visit(node.type)
        if node.name is not None:
            self.facts[node.name] = UNKNOWN
        self.visit_block(node.body)
        if node.name is not None:
            self.facts[node.name] = UNKNOWN

    def visit_Match(self, node: ast.Match) -> None:
        self.visit(node.subject)
        self.visit_paths([[], *([case] for case in node.cases)])

    def visit_match_case(self, node: ast.match_case) -> None:
        for part in ast.walk(node.pattern):
            if isinstance(part, (ast.MatchAs, ast.MatchStar)) and part.name is not None:
                self.facts[part.name] = UNKNOWN
            if isinstance(part, ast.MatchMapping) and part.rest is not None:
                self.facts[part.rest] = UNKNOWN
        if node.guard is not None:
            self.visit(node.guard)
        self.visit_block(node.body)

    def visit_withitem(self, node: ast.withitem) -> None:
        self.visit(node.context_expr)
        if node.optional_vars is not None:
            context = self.fact(node.context_expr)
            self.bind(node.optional_vars, context if context.kind in {
                "session", "async_session", "unit_of_work", "task_group",
            } else UNKNOWN)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.visit_block(node.decorator_list)
        self.on_function(node)
        self.visit_function(node.args, node, node.body)
        self.facts[node.name] = UNKNOWN

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.on_function(node)
        self.visit_function(node.args, node, [node.body])

    def visit_function(self, arguments: ast.arguments, node: ast.AST, body: list[ast.AST]) -> None:
        self.visit_block([*arguments.defaults, *(arg for arg in arguments.kw_defaults if arg is not None)])
        facts, repeats = self.facts, self.repeats
        asynchronous = self.in_async_function
        self.in_async_function = isinstance(node, ast.AsyncFunctionDef)
        effects = self.index.blocks[node]
        self.facts, self.repeats = facts.copy(), []
        self.facts.update(dict.fromkeys(effects.binds | effects.adds | effects.external, UNKNOWN))
        for arg in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]:
            parameters = frozenset({arg.arg}) if self.track_iterations else frozenset()
            self.facts[arg.arg] = Fact(annotation_kind(arg.annotation, facts), origin=arg, parameters=parameters)
        if arguments.vararg is not None:
            self.facts[arguments.vararg.arg] = Fact("tuple", origin=arguments.vararg)
        if arguments.kwarg is not None:
            self.facts[arguments.kwarg.arg] = Fact("dict", origin=arguments.kwarg)
        self.facts.update(self.typed_fields.get(node, {}))
        self.visit_block(body)
        self.facts, self.repeats = facts, repeats
        self.in_async_function = asynchronous

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.visit_block([*node.decorator_list, *node.bases, *node.keywords])
        previous = self.facts
        self.facts = previous.copy()
        if self.track_iterations:
            self.learn_fields(node.body)
        self.visit_block(node.body)
        self.facts = previous
        self.facts[node.name] = UNKNOWN

    def learn_fields(self, body: list[ast.stmt]) -> None:
        methods = [stmt for stmt in body if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))]
        constructor = next((method for method in methods if method.name == "__init__"), None)
        if constructor is None:
            return
        args = [*constructor.args.posonlyargs, *constructor.args.args]
        if not args:
            return
        receiver = args[0].arg
        scope = self.facts | {
            arg.arg: Fact(annotation_kind(arg.annotation, self.facts))
            for arg in [*args, *constructor.args.kwonlyargs]
        }
        fields = {}
        for stmt in constructor.body:
            if isinstance(stmt, ast.Assign):
                targets, kind = stmt.targets, value_fact(stmt.value, scope).kind
            elif isinstance(stmt, ast.AnnAssign):
                targets = [stmt.target]
                kind = annotation_kind(stmt.annotation, scope) or value_fact(stmt.value, scope).kind
            else:
                continue
            for target in targets:
                if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == receiver:
                    fields[target.attr] = kind
        for method in methods:
            positional = [*method.args.posonlyargs, *method.args.args]
            if positional:
                self.typed_fields[method] = {
                    f"{positional[0].arg}.{name}": Fact(kind)
                    for name, kind in fields.items() if kind in {"session", "async_session", "unit_of_work"}
                }

    def aliases(self, names: set[str]) -> set[str]:
        if not names:
            return names
        origins = {
            self.facts[name].origin for name in names
            if name in self.facts and self.facts[name].origin is not None
        }
        return names | {name for name, fact in self.facts.items() if fact.origin in origins} if origins else names

    def prepare_repeat(self, node: ast.AST, source: ast.AST | None, targets: set[str], effects: Effects) -> Repeat:
        growth = self.aliases(effects.grows | effects.adds)
        changes = effects.binds | self.aliases(effects.mutates | effects.adds)
        strings = {
            name for name in effects.adds - effects.binds
            if self.facts.get(name, UNKNOWN).kind == "str"
        }
        collection = source.func.value if isinstance(source, ast.Call) and isinstance(source.func, ast.Attribute) else source
        size = self.fact(source).size if root_name(collection) not in growth else None
        batched = isinstance(source, ast.Call) and reference(source.func, self.facts) == "itertools.batched"
        repeat = Repeat(
            node, size is not None and size <= SMALL, targets, changes, self.aliases(effects.sorts),
            strings, source=source, batched=batched, bounded=size is not None,
        )
        self.facts = self.facts.copy()
        for name in growth & self.facts.keys() - effects.binds:
            self.facts[name] = replace(self.facts[name], size=None, integer=None)
        self.facts.update(dict.fromkeys(effects.binds, UNKNOWN))
        return repeat

    def visit_For(self, node: ast.For) -> None:
        self.visit(node.iter)
        initial = self.facts
        repeat = self.prepare_repeat(node, node.iter, target_names(node.target), self.index.blocks[node])
        self.repeats.append(repeat)
        self.bind(node.target, self.iteration_fact(repeat))
        self.repeats.pop()
        self.visit_explicit_repeat(repeat, node.body, initial, node.orelse)

    visit_AsyncFor = visit_For

    def visit_While(self, node: ast.While) -> None:
        initial = self.facts
        effects = self.index.blocks[node]
        repeat = self.prepare_repeat(node, None, set(), effects)
        if self.track_iterations:
            for name in effects.arithmetic:
                fact = initial.get(name, UNKNOWN)
                if fact.kind in {"float", "int"}:
                    self.facts[name] = replace(fact, integer=None, iterations=fact.iterations | {node})
        self.visit_explicit_repeat(repeat, [node.test, *node.body], initial, node.orelse)

    def iteration_fact(self, repeat: Repeat) -> Fact:
        return Fact(iterations=frozenset({repeat.node})) if self.track_iterations else UNKNOWN

    def visit_explicit_repeat(
        self, repeat: Repeat, body: list[ast.AST], initial: dict[str, Fact], tail: list[ast.AST]
    ) -> None:
        self.repeats.append(repeat)
        self.on_explicit_repeat(repeat.node)
        self.visit_block(body)
        self.repeats.pop()
        self.merge([initial, self.facts])
        self.visit_block(tail)

    def comprehension(self, node: ast.AST) -> None:
        self.visit(node.generators[0].iter)
        initial = self.facts
        self.facts = self.facts.copy()
        count = len(node.generators)
        for index, generator in enumerate(node.generators):
            if index:
                self.visit(generator.iter)
            size = None if generator.is_async else self.fact(generator.iter).size
            targets = target_names(generator.target)
            repeat = Repeat(
                generator.iter, size is not None and size <= SMALL, targets,
                changes=targets, comprehension=True, source=generator.iter,
                bounded=size is not None,
            )
            self.repeats.append(repeat)
            self.on_comprehension_repeat(node, repeat)
            self.bind(generator.target, self.iteration_fact(repeat))
            self.visit_block(generator.ifs)
        self.visit_block([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt])
        del self.repeats[-count:]
        effects = self.index.blocks[node]
        if effects.binds or effects.grows:
            changed = effects.binds | self.aliases(effects.grows)
            following = initial.copy()
            following.update({name: self.facts.get(name, UNKNOWN) for name in changed})
            self.merge([initial, following])
        else:
            self.facts = initial

    visit_ListComp = visit_DictComp = visit_SetComp = visit_GeneratorExp = comprehension

    def on_explicit_repeat(self, node: ast.AST) -> None:
        pass

    def on_comprehension_repeat(self, node: ast.AST, repeat: Repeat) -> None:
        pass

    def on_function(self, node: Function) -> None:
        pass
