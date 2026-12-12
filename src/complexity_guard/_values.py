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
}

_SELECT_STEPS = frozenset({
    "where", "filter", "filter_by", "join", "join_from", "outerjoin", "outerjoin_from", "options",
    "select_from", "order_by", "limit", "offset", "distinct", "group_by", "having", "with_for_update",
    "execution_options", "params", "add_columns", "with_only_columns", "union", "union_all", "fetch",
})
_SQL_TYPES = {
    "Session": "session", "AsyncSession": "async_session", "sessionmaker": "session_factory",
    "async_sessionmaker": "async_session_factory", "Select": "select", "CompoundSelect": "select",
}
_FACTORIES = {"session_factory": "session", "async_session_factory": "async_session"}
_SQL_AGGREGATES = frozenset(f"sqlalchemy.func.{name}" for name in ("avg", "count", "max", "min", "sum"))
_SQL_DML = frozenset(
    f"{namespace}.{operation}"
    for namespace in ("sqlalchemy", "sqlalchemy.sql", "sqlalchemy.sql.dml", "sqlalchemy.sql.expression")
    for operation in ("insert", "update", "delete")
)


def sql_kind(path: str) -> str:
    name = path.rsplit(".", 1)[-1]
    if path.startswith("sqlalchemy."):
        return _SQL_TYPES.get(name, "")
    if ".db." in path and not path.startswith(".") and name == "UnitOfWork":
        return "unit_of_work"
    return ""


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
    if kind := sql_kind(path):
        return kind
    if path in _CONSTRUCTORS:
        return _CONSTRUCTORS[path]
    for prefix in ("typing.", "collections.abc."):
        if path.startswith(prefix):
            return ANNOTATIONS.get(path[len(prefix):], "")
    if isinstance(node, ast.Name) and node.id not in facts:
        return ANNOTATIONS.get(node.id, "")
    return ""


def value_fact(node: ast.AST | None, facts: dict[str, Fact]) -> Fact:
    if isinstance(node, ast.Await):
        awaited = value_fact(node.value, facts)
        return awaited if awaited.kind == "sql_result" else UNKNOWN
    if isinstance(node, ast.Name):
        return facts.get(node.id, UNKNOWN)
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Name):
            field = facts.get(f"{node.value.id}.{node.attr}")
            if field is not None:
                return field
        owner = value_fact(node.value, facts)
        if owner.kind == "unit_of_work" and node.attr == "session":
            return Fact("async_session", origin=node)
        return Fact(reference=reference(node, facts))
    if isinstance(node, ast.IfExp):
        branches = [value_fact(node.body, facts), value_fact(node.orelse, facts)]
        first, second = branches
        if first.kind and first.kind == second.kind:
            size = max(first.size, second.size) if first.size is not None and second.size is not None else None
            return Fact(first.kind, size, node)
        return UNKNOWN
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
    if path == "min" and len(node.args) >= 2 and not node.keywords:
        return Fact(origin=node)
    if path == "asyncio.TaskGroup":
        return Fact("task_group", origin=node)
    if kind := sql_kind(path):
        if kind in _FACTORIES:
            configured = next((kw.value for kw in node.keywords if kw.arg == "class_"), None)
            if configured is not None:
                session = sql_kind(reference(configured, facts))
                kind = f"{session}_factory" if session in {"session", "async_session"} else ""
        return Fact(kind, origin=node)
    if path in {"sqlalchemy.select", "sqlalchemy.sql.select", "sqlalchemy.sql.expression.select"}:
        advisory = any(
            isinstance(child, ast.Call)
            and reference(child.func, facts).startswith("sqlalchemy.func.pg_advisory_")
            for arg in node.args for child in ast.walk(arg)
        )
        aggregate = bool(node.args) and all(
            isinstance(arg, ast.Call) and
            reference(arg.func, facts) in _SQL_AGGREGATES
            for arg in node.args
        )
        return UNKNOWN if advisory else Fact("select", origin=node, sql_bound="singleton" if aggregate else "")
    if path in _SQL_DML:
        return Fact("sql_write", origin=node)
    if isinstance(node.func, (ast.Name, ast.Call)) and (factory := _FACTORIES.get(value_fact(node.func, facts).kind)):
        return Fact(factory, origin=node)
    kind = _CONSTRUCTORS.get(path, "")
    if kind:
        size = None
        if not node.keywords:
            if not node.args:
                size = 0
            elif len(node.args) == 1 and not isinstance(node.args[0], ast.Starred):
                source = value_fact(node.args[0], facts)
                if kind != "str" or source.kind == "str":
                    size = source.size
        return Fact(kind, size, node)
    if isinstance(node.func, ast.Attribute):
        receiver = value_fact(node.func.value, facts)
        owner = receiver.kind
        if owner == "dict" and node.func.attr in {"items", "keys", "values"} and not (node.args or node.keywords):
            return Fact("dict_view", receiver.size, receiver.origin)
        if owner in _FACTORIES and node.func.attr == "begin":
            return Fact(_FACTORIES[owner], origin=node)
        if owner == "select" and node.func.attr in _SELECT_STEPS:
            return Fact("select", origin=node, sql_bound=select_bound(node, receiver))
        if owner == "sql_write" and node.func.attr in {"values", "where", "returning", "execution_options", "ordered_values"}:
            return Fact("sql_write", origin=node)
        if owner in {"session", "async_session"} and node.func.attr in {"execute", "scalars"}:
            statement = value_fact(call_argument(node, 0, "statement"), facts)
            if statement.kind == "select":
                return Fact("sql_result", origin=node, sql_bound=statement.sql_bound)
        if owner == "sql_result" and node.func.attr in {"scalars", "mappings", "unique", "tuples", "yield_per"}:
            return Fact("sql_result", origin=node, sql_bound=receiver.sql_bound)
        if owner == "str" and node.func.attr in {"split", "rsplit", "splitlines"}:
            return Fact("list", origin=node)
        if owner == "str" and node.func.attr in {"format", "join"}:
            return Fact("str", origin=node)
    return UNKNOWN


def call_argument(node: ast.Call, index: int, name: str) -> ast.expr | None:
    if index < len(node.args):
        return node.args[index]
    return next((keyword.value for keyword in node.keywords if keyword.arg == name), None)


def select_bound(node: ast.Call, receiver: Fact) -> str:
    method = node.func.attr
    if method in {"union", "union_all"}:
        return ""
    if method in {"limit", "fetch"}:
        count = call_argument(node, 0, "limit" if method == "limit" else "count")
        # A percentage or WITH TIES fetch is not a fixed row bound.
        if count is None or isinstance(count, ast.Constant) and count.value is None:
            return ""
        flags = [*node.args[1:], *(kw.value for kw in node.keywords if kw.arg in {"percent", "with_ties"})]
        if any(not (
            isinstance(flag, ast.Constant) and flag.value is False
        ) for flag in flags):
            return ""
        return "limit"
    if receiver.sql_bound == "singleton" and method in {"group_by", "add_columns", "with_only_columns"}:
        return ""
    return receiver.sql_bound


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
