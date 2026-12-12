"""Локальные факты о значениях и изменениях в исходном коде."""

import ast
from dataclasses import dataclass, field

COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
SMALL = 8

BUILTINS = frozenset({"dict", "frozenset", "list", "max", "min", "next", "range", "set", "sorted", "str", "sum", "tuple"})
ANNOTATIONS = {
    **{name: name for name in ("list", "tuple", "dict", "set", "frozenset", "str", "deque")},
    "List": "list",
    "Tuple": "tuple",
    "Dict": "dict",
    "Set": "set",
    "FrozenSet": "frozenset",
    "Deque": "deque",
    "Sequence": "sequence",
    "MutableSequence": "sequence",
    "int": "int",
}
GROWTH = frozenset({"append", "appendleft", "extend", "extendleft", "insert", "add", "update", "setdefault"})
MUTATIONS = GROWTH | {"clear", "pop", "popleft", "popitem", "remove", "discard", "reverse", "rotate"}


@dataclass(frozen=True)
class Fact:
    """Тип, верхняя граница длины и происхождение локального значения."""

    kind: str = ""
    size: int | None = None
    origin: ast.AST | None = None
    integer: int | None = None
    reference: str = ""
    iterations: frozenset[ast.AST] = frozenset()
    parameters: frozenset[str] = frozenset()
    sql_bound: str = ""


UNKNOWN = Fact()


def target_names(node: ast.AST) -> set[str]:
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, (ast.List, ast.Tuple)):
        return {name for element in node.elts for name in target_names(element)}
    if isinstance(node, ast.Starred):
        return target_names(node.value)
    return set()


def root_name(node: ast.AST) -> str | None:
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def loaded_names(node: ast.AST) -> set[str]:
    return {
        child.id for child in ast.walk(node)
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
    }


def child_collection_root(node: ast.AST) -> str | None:
    while True:
        if isinstance(node, (ast.Attribute, ast.Subscript)):
            node = node.value
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr not in {"items", "keys", "values", "get"}:
                return None
            node = node.func.value
        else:
            return node.id if isinstance(node, ast.Name) else None


def simple_path(node: ast.AST) -> bool:
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name)


@dataclass
class Effects:
    """Изменения, которые могут произойти в блоке с повторением."""

    binds: set[str] = field(default_factory=set)
    grows: set[str] = field(default_factory=set)
    mutates: set[str] = field(default_factory=set)
    sorts: set[str] = field(default_factory=set)
    adds: set[str] = field(default_factory=set)
    arithmetic: set[str] = field(default_factory=set)
    external: set[str] = field(default_factory=set)

    def include(self, other: "Effects") -> None:
        self.binds.update(other.binds)
        self.grows.update(other.grows)
        self.mutates.update(other.mutates)
        self.sorts.update(other.sorts)
        self.adds.update(other.adds)
        self.arithmetic.update(other.arithmetic)
        self.external.update(other.external)


class EffectIndex(ast.NodeVisitor):
    """Собрать изменения в циклах и привязки имён в областях видимости."""

    def __init__(self) -> None:
        self.blocks: dict[ast.AST, Effects] = {}
        self.current = Effects()

    def block(self, node: ast.AST, nodes: list[ast.AST], propagate: bool = True) -> None:
        parent = self.current
        self.current = self.blocks[node] = Effects()
        for child in nodes:
            self.visit(child)
        if propagate:
            parent.include(self.current)
        self.current = parent

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.current.binds.add(node.id)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.change(node.value, self.current.mutates)
        self.generic_visit(node)

    visit_Subscript = visit_Attribute

    def change(self, value: ast.AST, names: set[str]) -> None:
        if (name := root_name(value)) is not None:
            names.add(name)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self.slice_store(target)
        self.generic_visit(node)

    def slice_store(self, node: ast.AST) -> None:
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            self.change(node.value, self.current.grows)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if node.value is not None:
            self.slice_store(node.target)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if isinstance(node.target, ast.Name) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv)):
            self.current.arithmetic.add(node.target.id)
        if isinstance(node.op, (ast.Add, ast.Mult)) and isinstance(node.target, ast.Name):
            self.current.adds.add(node.target.id)
            self.visit(node.value)
        else:
            self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr in GROWTH:
                self.change(node.func.value, self.current.grows)
            if attr in MUTATIONS:
                self.change(node.func.value, self.current.mutates)
            if attr == "sort":
                self.change(node.func.value, self.current.sorts)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self.visit(node.iter)
        self.block(node, [node.target, *node.body])
        for child in node.orelse:
            self.visit(child)

    visit_AsyncFor = visit_For

    def visit_While(self, node: ast.While) -> None:
        self.block(node, [node.test, *node.body])
        for child in node.orelse:
            self.visit(child)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        for child in [*node.decorator_list, node.args]:
            self.visit(child)
        self.current.binds.add(node.name)
        self.block(node, node.body, propagate=False)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self.visit(node.args)
        self.block(node, [node.body], propagate=False)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.current.binds.add(node.name)
        for child in [*node.decorator_list, *node.bases, *node.keywords]:
            self.visit(child)
        self.block(node, node.body, propagate=False)

    def comprehension(self, node: ast.AST) -> None:
        self.visit(node.generators[0].iter)
        repeated = list(node.generators[0].ifs)
        for generator in node.generators[1:]:
            repeated.extend([generator.iter, *generator.ifs])
        repeated.extend([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt])
        self.block(node, repeated)

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = comprehension

    def visit_Import(self, node: ast.Import) -> None:
        self.current.binds.update(alias.asname or alias.name.split(".")[0] for alias in node.names)

    visit_ImportFrom = visit_Import

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name is not None:
            self.current.binds.add(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name is not None:
            self.current.binds.add(node.name)
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest is not None:
            self.current.binds.add(node.rest)
        self.generic_visit(node)

    def visit_Global(self, node: ast.Global) -> None:
        self.current.external.update(node.names)

    visit_Nonlocal = visit_Global


def join_facts(paths: list[dict[str, Fact]]) -> dict[str, Fact]:
    """Сохранить только свойства, которые совпадают во всех ветвях."""
    merged: dict[str, Fact] = {}
    for name in set().union(*paths):
        facts = [path.get(name, UNKNOWN) for path in paths]
        first = facts[0]
        if all(fact == first for fact in facts):
            merged[name] = first
        else:
            kind = first.kind if all(fact.kind == first.kind for fact in facts) else ""
            size = first.size if kind and all(fact.size == first.size for fact in facts) else None
            merged[name] = Fact(
                kind, size,
                iterations=frozenset.intersection(*(f.iterations for f in facts)),
                parameters=frozenset.intersection(*(f.parameters for f in facts)),
                sql_bound=first.sql_bound if kind and all(f.sql_bound == first.sql_bound for f in facts) else "",
            )
    return merged
