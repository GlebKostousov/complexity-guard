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



def test_accepted_call_requires_exact_depth_name_path_and_reason() -> None:
    from complexity_guard.config import Config

    source = """
def lookup(rows):
    for row in rows:
        for cell in row:
            process(cell)
def update(batches):
    for batch in batches:
        lookup(batch)
def local(loop_values):
    for outer in loop_values:
        for middle in outer:
            for inner in middle:
                process(inner)
"""
    config = Config(call_loops="file", block_call_depth=True)

    def diagnoses(text):
        return [v for v in check_source(text, config) if v.code in {"CG001", "CG014"}]

    finding = next(v for v in diagnoses(source) if v.code == "CG014")
    assert finding.severity == "error" and finding.depth == 3 and finding.path_token
    suffix = "работаем только с заранее выделенной коллекцией малых справочников"
    accepted = f"accepted-call lookup depth=3 path={finding.path_token} — {suffix}"

    def annotated(mark):
        return source.replace("        lookup(batch)", f"        # complexity-guard: {mark}\n        lookup(batch)")

    assert [v.code for v in diagnoses(annotated(accepted))] == ["CG001"]
    for invalid in (
        accepted.replace("lookup", "different"),
        accepted.replace("depth=3", "depth=4"),
        accepted.replace("depth=3", "depth=2"),
        accepted.replace(f"path={finding.path_token} ", ""),
        accepted.replace(finding.path_token, "0" * 20),
        accepted.replace(suffix, "проверено"),
        accepted.replace(suffix, ""),
    ):
        assert [v.code for v in diagnoses(annotated(invalid))] == ["CG014", "CG001"]

    warning_config = Config(call_loops="file")
    warning = next(v for v in check_source(source, warning_config) if v.code == "CG014")
    marked_warning = accepted.replace(finding.path_token, warning.path_token)
    assert not any(v.code == "CG014" for v in check_source(annotated(marked_warning), warning_config))
    assert next(v for v in diagnoses(annotated(marked_warning)) if v.code == "CG014").severity == "error"


def test_accepted_call_reports_a_new_route_at_the_same_depth() -> None:
    from complexity_guard.config import Config

    source = """
def lookup(rows):
    for row in rows:
        for cell in row:
            process(cell)

def wrap(rows):
    lookup(rows)

def update(batches):
    for batch in batches:
        wrap(batch)
"""
    config = Config(call_loops="file", block_call_depth=True)

    def calls(text):
        return [v for v in check_source(text, config) if v.code == "CG014"]

    finding, = calls(source)
    accepted = source.replace(
        "        wrap(batch)",
        f"        # complexity-guard: accepted-call wrap depth=3 path={finding.path_token} — каталог заранее ограничен договором\n"
        "        wrap(batch)",
    )
    assert not calls(accepted)

    second_loop = accepted.replace(
        "            process(cell)",
        "            process(cell)\n"
        "    for alternate in rows:\n"
        "        for value in alternate:\n"
        "            process(value)",
    )
    alternative, = calls(second_loop)
    assert (alternative.depth, alternative.severity) == (3, "error")
    assert alternative.path_token != finding.path_token
    assert alternative.call_chain[-1] == "Loop <string>:7"

    second_call = accepted.replace("    lookup(rows)\n", "    lookup(rows)\n    other_lookup(rows)\n")
    second_call += source[source.index("def lookup"):source.index("def wrap")].replace("def lookup", "def other_lookup")
    alternative, = calls(second_call)
    assert (alternative.depth, alternative.severity) == (3, "error")
    assert "other_lookup()" in alternative.call_chain


def test_accepted_call_in_comprehension_matches_one_of_two_calls_on_same_line() -> None:
    from complexity_guard.config import Config

    source = """
def lookup(rows):
    for row in rows:
        for cell in row:
            process(cell)

def update(batches):
    for batch in batches:
        results = [
            (lookup(batch), lookup(batch))
            for _ in steps
        ]
"""
    config = Config(call_loops="file", block_call_depth=True)
    findings = [v for v in check_source(source, config) if v.code == "CG014"]
    assert len(findings) == 2 and findings[0].line == findings[1].line
    assert findings[0].path_token != findings[1].path_token
    annotated = source.replace(
        "            (lookup(batch), lookup(batch))",
        f"            # complexity-guard: accepted-call lookup depth=3 path={findings[1].path_token} — размер входного справочника ограничен\n"
        "            (lookup(batch), lookup(batch))",
    )
    remaining, = [v for v in check_source(annotated, config) if v.code == "CG014"]
    assert remaining.path_token == findings[0].path_token



def test_accepted_paths_cannot_accept_two_invocations_from_the_same_line() -> None:
    from complexity_guard.config import Config

    source = """
def lookup(rows):
    for row in rows:
        for cell in row:
            process(cell)
def update(batches):
    for batch in batches:
        consume(lookup(batch), lookup(batch))
"""
    config = Config(call_loops="file", block_call_depth=True, all_call_paths=True)

    def find(text):
        return [v for v in check_source(text, config) if v.code == "CG014"]

    first, second = find(source)
    tested = f"3:{first.path_token},3:{second.path_token}"

    def annotated(paths):
        return source.replace(
            "        consume(",
            f"        # complexity-guard: accepted-call lookup paths={paths} — справочник имеет ограниченный размер\n"
            "        consume(",
        )

    remaining, = find(annotated(tested))
    assert remaining.path_token == second.path_token
    for invalid in (f"2:{first.path_token},3:{second.path_token}", f"3:{first.path_token},3:{first.path_token}", f"3:{first.path_token},bad"):
        assert [v.path_token for v in find(annotated(invalid))] == [first.path_token, second.path_token]


def test_runtime_audit_warns_about_unused_loop_and_call_paths_only_in_project() -> None:
    from dataclasses import replace

    from complexity_guard.config import Config

    source = """
def lookup(rows):
    for row in rows:
        # complexity-guard: reviewed-loop — строки читаются один раз
        for cell in row:
            process(cell)
def update(batches):
    # complexity-guard: reviewed-loop — входной справочник обновляется однократно
    for batch in batches:
        lookup(batch)
"""
    config = Config(call_loops="project", check_runtime_costs=True, warn_loop_depth=2)
    route, = [v for v in check_source(source, config) if v.code == "CG014"]
    stale = "1" * 20
    annotated = source.replace(
        "        lookup(batch)",
        f"        # complexity-guard: accepted-call lookup paths=3:{route.path_token},3:{stale} — справочник имеет ограниченный размер\n"
        "        lookup(batch)",
    )
    findings = check_source(annotated, config)
    assert [v.symbol for v in findings if v.code == "CG022"] == [
        "reviewed-loop", f"accepted-call lookup 3:{stale}",
    ]
    assert [v.depth for v in findings if v.code == "CG014"] == [2]
    assert all(v.code != "CG013" for v in findings)
    assert not any(v.code == "CG022" for v in check_source(annotated, replace(config, call_loops="file")))
