"""Тесты для механизма подавления нарушений через inline-комментарии # noqa."""

from complexity_guard.checker import check_source


def test_suppress_cg001_with_specific_code() -> None:
    """Проверь подавление правила CG001 через конкретный код noqa: CG001."""
    source = """
def process(matrix):
    for a in matrix:
        for b in a:
            for c in b:  # noqa: CG001
                print(c)
"""
    violations = check_source(source)
    assert not any(v.code == "CG001" for v in violations)


def test_suppress_cg001_with_complexity_keyword() -> None:
    """Проверь подавление через ключевое слово noqa: complexity."""
    source = """
def process(matrix):
    for a in matrix:
        for b in a:
            for c in b:  # noqa: complexity
                print(c)
"""
    violations = check_source(source)
    assert not any(v.code == "CG001" for v in violations)


def test_suppress_cg001_with_bare_noqa() -> None:
    """Проверь подавление всех правил через универсальный комментарий # noqa."""
    source = """
def process(matrix):
    for a in matrix:
        for b in a:
            for c in b:  # noqa
                print(c)
"""
    violations = check_source(source)
    assert len(violations) == 0


def test_suppress_cg002_on_def_line() -> None:
    """Проверь подавление CG002 на строке определения функции def."""
    source = """
def complex_func(x):  # noqa: CG002
    if x == 1:
        return 1
    elif x == 2:
        return 2
    elif x == 3:
        return 3
    elif x == 4:
        return 4
    elif x == 5:
        return 5
    return 0
"""
    violations = check_source(source)
    assert not any(v.code == "CG002" for v in violations)


def test_suppress_cg003_and_cg004_multiple_codes() -> None:
    """Проверь одновременное подавление нескольких кодов через запятую."""
    source = """
def complex_branches_and_returns(x):  # noqa: CG003, CG004
    if x == 1:
        return 1
    elif x == 2:
        return 2
    elif x == 3:
        return 3
    elif x == 4:
        return 4
    elif x == 5:
        return 5
    elif x == 6:
        return 6
    elif x == 7:
        return 7
    return 0
"""
    violations = check_source(source)
    assert not any(v.code in {"CG003", "CG004"} for v in violations)


def test_suppress_with_decorator_line() -> None:
    """Проверь распространение комментария noqa со строки декоратора."""
    source = """
@some_decorator  # noqa: complexity
def complex_func(x):
    if x == 1:
        return 1
    elif x == 2:
        return 2
    elif x == 3:
        return 3
    elif x == 4:
        return 4
    elif x == 5:
        return 5
    return 0
"""
    violations = check_source(source)
    assert not any(v.code == "CG002" for v in violations)


def test_case_insensitive_noqa() -> None:
    """Проверь регистронезависимость кодов в комментарии noqa."""
    source = """
def complex_func(x):  # noqa: cg002
    if x == 1:
        return 1
    elif x == 2:
        return 2
    elif x == 3:
        return 3
    elif x == 4:
        return 4
    elif x == 5:
        return 5
    return 0
"""
    violations = check_source(source)
    assert not any(v.code == "CG002" for v in violations)


def test_unrelated_noqa_does_not_suppress() -> None:
    """Убедись, что посторонний код noqa (например F401) не подавляет правила CG."""
    source = """
def process(matrix):
    for a in matrix:
        for b in a:
            for c in b:  # noqa: F401
                print(c)
"""
    violations = check_source(source)
    cg001 = [v for v in violations if v.code == "CG001"]
    assert len(cg001) == 1


def test_suppress_cg005_cg006_cg007_cg008() -> None:
    """Проверь подавление новых правил алгоритмической сложности."""
    source = """
def process(items: list[int], target: list[int]):
    s = ""
    for x in items:
        if x in target:  # noqa: CG005
            items.index(x)  # noqa: CG006
            s += "a"  # noqa: CG007

    grid = [[val for val in row] for row in items]  # noqa: CG008
"""
    violations = check_source(source)
    assert len(violations) == 0



def test_performance_suppressions_accept_new_codes_and_only_comments() -> None:
    from complexity_guard.config import Config

    source = """
for row in rows:
    check(row.id in set(ids))  # noqa: CG010 — rebuilt deliberately
    check(sorted(users))  # noqa: complexity
    uow.session.get(User, row.id)  # noqa: CG012
    capture(sorted(users), "# noqa: CG011")
"""
    violations = check_source(source, Config(check_n_plus_one=True))
    assert [(v.code, v.line) for v in violations] == [("CG011", 6)]



def test_reviewed_loop_applies_only_to_the_following_header() -> None:
    from complexity_guard.config import Config

    source = """
def run(groups, names: list):
    for group in groups:
        # complexity-guard: reviewed-loop — перебираем только три фиксированных статуса
        for state in (
            State.OPEN, State.DONE, State.STOPPED
        ):
            if state in names:
                use(state)
            # complexity-guard: reviewed-loop — перебираем только три фиксированных статуса
            for item in group.items:
                use(item)
        for item in group.items:
            use(item)
"""
    violations = check_source(source, Config(warn_loop_depth=2))
    assert [(v.code, v.line) for v in violations if v.code in {"CG001", "CG005", "CG013"}] == [
        ("CG005", 8), ("CG001", 11), ("CG013", 13),
    ]


def test_reviewed_loop_rejects_placeholder_distant_and_non_comment_markers() -> None:
    from complexity_guard.config import Config

    source = """
for group in groups:
    # complexity-guard: reviewed-loop
    for a in group.a:
        use(a)
    # complexity-guard: reviewed-loop — TODO уточнить размер коллекции
    for b in group.b:
        use(b)
    # complexity-guard: reviewed-loop — просто нужно отключить предупреждение
    for c in group.c:
        use(c)
    # complexity-guard: reviewed-loop — ограничено количеством статусов

    for d in group.d:
        use(d)
    source = "# complexity-guard: reviewed-loop — ограничено количеством статусов"
    for e in group.e:  # noqa: CG013
        use(e)
      # complexity-guard: reviewed-loop — ограничено количеством статусов
    for f in group.f:
        use(f)
"""
    assert [v.line for v in check_source(source, Config(warn_loop_depth=2)) if v.code == "CG013"] == [
        4, 7, 10, 14, 17, 20,
    ]



def test_reviewed_call_is_bound_to_call_name_depth_and_reason() -> None:
    from complexity_guard.config import Config

    source = """
def lookup(items):
    for item in items:
        use(item)
def orders(batches):
    for batch in batches:
        # complexity-guard: reviewed-call lookup depth=2 — список ограничен тремя кодами
        result = lookup(batch)
        # complexity-guard: reviewed-loop — список ограничен тремя кодами
        lookup(batch)
        # complexity-guard: reviewed-call other depth=2 — список ограничен тремя кодами
        lookup(batch)
        # complexity-guard: reviewed-call lookup depth=2 — TODO уточнить объём списка
        lookup(batch)
        for group in batch:
            # complexity-guard: reviewed-call lookup depth=2 — список ограничен тремя кодами
            lookup(group)
"""
    violations = check_source(source, Config(call_loops="file", warn_loop_depth=2))
    assert [(v.code, v.line, v.depth) for v in violations if v.code in {"CG013", "CG014"}] == [
        ("CG014", 10, 2), ("CG014", 12, 2), ("CG014", 14, 2), ("CG013", 15, None), ("CG014", 17, 3),
    ]
