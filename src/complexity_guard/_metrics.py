"""Локальная цикломатическая сложность функций и лямбд."""

import ast

from ._facts import COMPREHENSIONS, FUNCTIONS

Function = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda
_DECISIONS = (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)
_BRANCHES = (ast.If, ast.IfExp, ast.ExceptHandler, ast.match_case)


def declaration_expressions(node: Function) -> list[ast.expr]:
    """Выражения, выполняемые при объявлении функции в её внешней области."""
    decorators = [] if isinstance(node, ast.Lambda) else node.decorator_list
    args = node.args
    return [*decorators, *args.defaults, *(arg for arg in args.kw_defaults if arg is not None)]


def function_metrics(node: Function) -> tuple[int, int, int]:
    """Сложность, ветвления и возвраты в теле одного callable."""
    complexity, branches, returns = 1, 0, 0
    stack = [node.body] if isinstance(node, ast.Lambda) else list(node.body)
    while stack:
        child = stack.pop()
        if isinstance(child, FUNCTIONS):
            stack.extend(declaration_expressions(child))
            continue
        if isinstance(child, _DECISIONS):
            complexity += 1
        elif isinstance(child, ast.match_case):
            complexity += pattern_checks(child.pattern) + int(child.guard is not None)
        elif isinstance(child, ast.BoolOp):
            complexity += len(child.values) - 1
        elif isinstance(child, COMPREHENSIONS):
            complexity += sum(1 + len(gen.ifs) for gen in child.generators)
        branches += isinstance(child, _BRANCHES)
        returns += isinstance(child, ast.Return)
        stack.extend(ast.iter_child_nodes(child))
    return complexity, branches, returns


def pattern_checks(pattern: ast.pattern) -> int:
    if isinstance(pattern, ast.MatchAs):
        return pattern_checks(pattern.pattern) if pattern.pattern is not None else 0
    if isinstance(pattern, ast.MatchOr):
        return sum(pattern_checks(option) for option in pattern.patterns)
    return 1 + sum(
        len(node.patterns) - 1
        for node in ast.walk(pattern)
        if isinstance(node, ast.MatchOr)
    )
