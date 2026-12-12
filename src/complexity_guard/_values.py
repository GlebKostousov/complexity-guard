"""Определение типов и границ размера по локальным выражениям."""

import ast

from ._facts import ANNOTATIONS, BUILTINS, SMALL, UNKNOWN, Fact


_LITERAL_KINDS = {
    ast.List: "list",
    ast.Tuple: "tuple",
    ast.Set: "set",
    ast.Dict: "dict",
    ast.ListComp: "list",
    ast.SetComp: "set",
    ast.DictComp: "dict",
    ast.JoinedStr: "str",
}
_CONSTRUCTORS = {
    "list": "list",
    "tuple": "tuple",
    "dict": "dict",
    "set": "set",
    "frozenset": "frozenset",
    "str": "str",
    "collections.deque": "deque",
    "sqlalchemy.orm.Session": "session",
    "sqlalchemy.ext.asyncio.AsyncSession": "session",
}


def reference(node: ast.AST, facts: dict[str, Fact]) -> str:
    if isinstance(node, ast.Name):
        if node.id in facts:
            return facts[node.id].reference
        return node.id if node.id in BUILTINS else ""
    if isinstance(node, ast.Attribute):
        base = reference(node.value, facts)
        return f"{base}.{node.attr}" if base else ""
    return ""


def annotation_kind(node: ast.AST | None, facts: dict[str, Fact]) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return annotation_kind(ast.parse(node.value, mode="eval").body, facts)
        except (SyntaxError, RecursionError):
            return ""
    if isinstance(node, ast.Subscript):
        return annotation_kind(node.value, facts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left = annotation_kind(node.left, facts)
        return left if left == annotation_kind(node.right, facts) else ""
    path = reference(node, facts) if node is not None else ""
    if path.startswith("sqlalchemy.") and path.rsplit(".", 1)[-1] in {"Session", "AsyncSession"}:
        return "session"
    if path in _CONSTRUCTORS:
        return _CONSTRUCTORS[path]
    for prefix in ("typing.", "collections.abc."):
        if path.startswith(prefix):
            return ANNOTATIONS.get(path[len(prefix):], "")
    if isinstance(node, ast.Name) and node.id not in facts:
        return ANNOTATIONS.get(node.id, "")
    return ""


def value_fact(node: ast.AST | None, facts: dict[str, Fact]) -> Fact:
    if isinstance(node, ast.Name):
        return facts.get(node.id, UNKNOWN)
    if isinstance(node, ast.Constant):
        if type(node.value) is int:
            return Fact("int", integer=node.value)
        if isinstance(node.value, str):
            return Fact("str", len(node.value), node)
        if isinstance(node.value, (bytes, int, float, complex)):
            return Fact(type(node.value).__name__)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        number = value_fact(node.operand, facts).integer
        if number is not None:
            return Fact("int", integer=-number if isinstance(node.op, ast.USub) else number)
    if type(node) in _LITERAL_KINDS:
        return Fact(_LITERAL_KINDS[type(node)], literal_size(node, facts), node)
    if isinstance(node, ast.Call):
        return call_fact(node, facts)
    return UNKNOWN


def literal_size(node: ast.AST, facts: dict[str, Fact]) -> int | None:
    if isinstance(node, ast.Dict):
        return len(node.keys) if None not in node.keys else None
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        total = 0
        for element in node.elts:
            if isinstance(element, ast.Starred):
                length = value_fact(element.value, facts).size
                if length is None:
                    return None
                total += length
            else:
                total += 1
        return total
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp)):
        total = 1
        for gen in node.generators:
            size = None if gen.is_async else value_fact(gen.iter, facts).size
            if size is None:
                return None
            total *= size
            if total > SMALL:
                return None
        return total
    return None


def call_fact(node: ast.Call, facts: dict[str, Fact]) -> Fact:
    path = reference(node.func, facts)
    if path == "range":
        return Fact("range", range_size(node, facts), node)
    kind = _CONSTRUCTORS.get(path, "")
    if kind:
        size = None
        if kind != "session" and not node.keywords:
            if not node.args:
                size = 0
            elif len(node.args) == 1 and not isinstance(node.args[0], ast.Starred):
                source = value_fact(node.args[0], facts)
                if kind != "str" or source.kind == "str":
                    size = source.size
        return Fact(kind, size, node)
    if isinstance(node.func, ast.Attribute):
        owner = value_fact(node.func.value, facts).kind
        if owner == "str" and node.func.attr in {"split", "rsplit", "splitlines"}:
            return Fact("list", origin=node)
        if owner == "str" and node.func.attr in {"format", "join"}:
            return Fact("str", origin=node)
    return UNKNOWN


def range_size(node: ast.Call, facts: dict[str, Fact]) -> int | None:
    if node.keywords or not 1 <= len(node.args) <= 3:
        return None
    args = [value_fact(arg, facts).integer for arg in node.args]
    if any(arg is None for arg in args):
        return None
    try:
        return len(range(*args))
    except (ValueError, OverflowError):
        return None
