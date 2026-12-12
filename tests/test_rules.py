"""Тесты для правил контроля сложности CG001-CG004."""

from textwrap import dedent

import pytest

from complexity_guard.checker import check_source
from complexity_guard.config import Config


def test_cg001_single_loop_passes() -> None:
    """Проверь успешный проход одиночного цикла."""
    source = """
def process(items):
    for item in items:
        print(item)
"""
    violations = check_source(source)
    assert not any(v.code == "CG001" for v in violations)


def test_cg001_double_loop_passes_by_default() -> None:
    """Проверь допустимость двойного цикла при лимите по умолчанию 2."""
    source = """
def process(matrix):
    for row in matrix:
        for val in row:
            print(val)
"""
    violations = check_source(source)
    assert not any(v.code == "CG001" for v in violations)


def test_cg001_triple_loop_triggers_violation() -> None:
    """Проверь фиксацию нарушения CG001 при тройной вложенности циклов."""
    source = """
def search_3d(cube):
    for plane in cube:
        for row in plane:
            for item in row:
                if item == 42:
                    return item
"""
    violations = check_source(source)
    cg001 = [v for v in violations if v.code == "CG001"]
    assert len(cg001) == 1
    assert cg001[0].line == 5
    assert "Loop nesting depth 3 exceeds limit of 2" in cg001[0].message


def test_cg001_async_for_counts_towards_depth() -> None:
    """Проверь учет асинхронных циклов async for в глубине вложенности."""
    source = """
async def fetch_all(streams):
    async for stream in streams:
        for chunk in stream:
            async for record in chunk:
                yield record
"""
    violations = check_source(source)
    cg001 = [v for v in violations if v.code == "CG001"]
    assert len(cg001) == 1
    assert cg001[0].line == 5


def test_cg001_comprehensions_do_not_increase_loop_depth() -> None:
    """Убедись, что списковые включения не увеличивают глубину for-циклов."""
    source = """
def transform(data):
    for row in data:
        items = [x * 2 for x in row if x > 0]
        mapped = {k: v for k, v in enumerate(items)}
        for item in items:
            pass
"""
    violations = check_source(source)
    assert not any(v.code == "CG001" for v in violations)


def test_cg001_custom_threshold() -> None:
    """Проверь работу настраиваемого порога глубины циклов."""
    source = """
def process(matrix):
    for row in matrix:
        for val in row:
            pass
"""
    config = Config(max_loop_depth=1)
    violations = check_source(source, config=config)
    cg001 = [v for v in violations if v.code == "CG001"]
    assert len(cg001) == 1
    assert "exceeds limit of 1" in cg001[0].message


def test_cg002_cyclomatic_complexity_below_threshold() -> None:
    """Проверь проход функции с цикломатической сложностью в пределах нормы."""
    source = """
def simple_decision(a, b):
    if a > 0:
        return a
    elif b > 0:
        return b
    return 0
"""
    violations = check_source(source)
    assert not any(v.code == "CG002" for v in violations)


def test_cg002_cyclomatic_complexity_exceeds_threshold() -> None:
    """Проверь фиксацию нарушения CG002 при превышении сложности функции."""
    source = """
def overly_complex(x):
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
    cg002 = [v for v in violations if v.code == "CG002"]
    assert len(cg002) == 1
    assert "cyclomatic complexity of 6" in cg002[0].message
    assert cg002[0].symbol == "overly_complex"


def test_cg002_boolean_operators_add_complexity() -> None:
    """Проверь учет логических операторов and/or в цикломатической сложности."""
    source = """
def bool_decision(a, b, c, d, e):
    if a and b and c and d and e:
        return True
    return False
"""
    violations = check_source(source)
    cg002 = [v for v in violations if v.code == "CG002"]
    assert len(cg002) == 1
    assert "cyclomatic complexity of 6" in cg002[0].message


def test_cg002_strict_mode() -> None:
    """Проверь работу строгого режима с порогом цикломатической сложности 3."""
    source = """
def moderate_func(x):
    if x > 10:
        return 1
    elif x > 5:
        return 2
    elif x > 0:
        return 3
    return 0
"""
    normal = check_source(source, config=Config(max_complexity=5))
    assert not any(v.code == "CG002" for v in normal)

    strict_cfg = Config(strict=True)
    strict_cfg.apply_strict_mode()
    strict_violations = check_source(source, config=strict_cfg)
    cg002 = [v for v in strict_violations if v.code == "CG002"]
    assert len(cg002) == 1
    assert "limit: 3" in cg002[0].message


def test_cg003_branches_within_threshold() -> None:
    """Проверь проход функции с допустимым количеством ветвлений."""
    source = """
def handle(val):
    if val == 1:
        pass
    elif val == 2:
        pass
    elif val == 3:
        pass
    elif val == 4:
        pass
    elif val == 5:
        pass
    elif val == 6:
        pass
"""
    violations = check_source(source)
    assert not any(v.code == "CG003" for v in violations)


def test_cg003_branches_exceeds_threshold() -> None:
    """Проверь фиксацию нарушения CG003 при превышении лимита ветвлений."""
    source = """
def handle_many(val):
    if val == 1:
        pass
    elif val == 2:
        pass
    elif val == 3:
        pass
    elif val == 4:
        pass
    elif val == 5:
        pass
    elif val == 6:
        pass
    elif val == 7:
        pass
"""
    violations = check_source(source)
    cg003 = [v for v in violations if v.code == "CG003"]
    assert len(cg003) == 1
    assert "has 7 branches" in cg003[0].message


def test_cg003_mixed_branch_types() -> None:
    """Проверь подсчет смешанных конструкций ветвления (if, ternary, match, except)."""
    source = """
def mixed_branches(x, y):
    try:
        a = 1 if x > 0 else 2
        if y > 10:
            pass
        elif y > 5:
            pass
        match x:
            case 1:
                pass
            case 2:
                pass
            case 3:
                pass
    except ValueError:
        pass
"""
    violations = check_source(source)
    cg003 = [v for v in violations if v.code == "CG003"]
    assert len(cg003) == 1
    assert "has 7 branches" in cg003[0].message


def test_cg004_returns_within_threshold() -> None:
    """Проверь допустимость функции с количеством return statements в пределах нормы."""
    source = """
def check_status(code):
    if code == 200:
        return "OK"
    if code == 400:
        return "Bad Request"
    if code == 404:
        return "Not Found"
    return "Unknown"
"""
    violations = check_source(source)
    assert not any(v.code == "CG004" for v in violations)


def test_cg004_returns_exceeds_threshold() -> None:
    """Проверь фиксацию нарушения CG004 при избыточном числе return statements."""
    source = """
def validate(x):
    if x < 0:
        return "negative"
    if x == 0:
        return "zero"
    if x == 1:
        return "one"
    if x == 2:
        return "two"
    if x == 3:
        return "three"
    return "other"
"""
    violations = check_source(source)
    cg004 = [v for v in violations if v.code == "CG004"]
    assert len(cg004) == 1
    assert "has 6 returns" in cg004[0].message


def test_nested_functions_do_not_leak_to_outer() -> None:
    """Убедись, что вложенные функции не влияют на метрики родительской функции."""
    source = """
def outer():
    def inner():
        if True:
            return 1
        return 2

    return inner()
"""
    violations = check_source(source)
    assert len(violations) == 0


def test_syntax_error_reported_gracefully() -> None:
    """Проверь корректное формирование CG000 при ошибке синтаксиса Python."""
    source = "def broken(:\n    pass"
    violations = check_source(source)
    assert len(violations) == 1
    assert violations[0].code == "CG000"
    assert "SyntaxError" in violations[0].message


def test_cg001_while_loop_nesting() -> None:
    """Проверь учет циклов while в глубине вложенности CG001."""
    source = """
def process(items):
    while items:
        for x in items:
            while x > 0:
                x -= 1
"""
    violations = check_source(source)
    cg001 = [v for v in violations if v.code == "CG001"]
    assert len(cg001) == 1
    assert cg001[0].line == 5


def test_cg005_linear_search_in_list_literal() -> None:
    """Проверь обнаружение поиска in [literal list] внутри цикла (CG005)."""
    source = """
def find_matches(items):
    for x in items:
        if x in [1, 2, 3, 4, 5, 6, 7, 8, 9]:
            print(x)
"""
    violations = check_source(source)
    cg005 = [v for v in violations if v.code == "CG005"]
    assert len(cg005) == 1
    assert "[1, 2, 3, 4, 5, 6, 7, 8, 9]" in cg005[0].message
    assert cg005[0].line == 4


def test_cg005_linear_search_in_typed_list() -> None:
    """Проверь обнаружение поиска in sequence по аннотации типа (CG005)."""
    source = """
from typing import Sequence

def check_users(active_ids: list[int], banned_ids: Sequence[int]):
    for uid in active_ids:
        if uid in banned_ids:
            pass
"""
    violations = check_source(source)
    cg005 = [v for v in violations if v.code == "CG005"]
    assert len(cg005) == 1
    assert "banned_ids" in cg005[0].message
    assert cg005[0].line == 6


def test_cg005_linear_search_in_assigned_list() -> None:
    """Проверь обнаружение поиска по списку, присвоенному ранее (CG005)."""
    source = """
def process_data(raw_text: str, targets: str):
    forbidden = raw_text.split(",")
    for item in targets.split():
        if item in forbidden:
            pass
"""
    violations = check_source(source)
    cg005 = [v for v in violations if v.code == "CG005"]
    assert len(cg005) == 1
    assert "forbidden" in cg005[0].message


def test_cg005_linear_search_in_list_comp() -> None:
    """Проверь обнаружение поиска in [comp] внутри цикла (CG005)."""
    source = """
def match_records(records, users):
    for r in records:
        if r.uid in [u.id for u in users]:
            pass
"""
    violations = check_source(source)
    cg005 = [v for v in violations if v.code == "CG005"]
    assert len(cg005) == 1


def test_cg005_safe_set_and_dict_search() -> None:
    """Убедись, что O(1) поиск в set и dict не вызывает нарушений CG005."""
    source = """
def safe_check(items: list[int], allowed_set: set[int], lookup_dict: dict[int, str]):
    for item in items:
        if item in allowed_set:
            pass
        if item in lookup_dict:
            pass
"""
    violations = check_source(source)
    assert not any(v.code == "CG005" for v in violations)


def test_cg005_safe_constant_tuple() -> None:
    """Убедись, что проверка по небольшому кортежу констант считается O(1)."""
    source = """
def check_status(orders):
    for order in orders:
        if order.status in ("pending", "completed"):
            pass
"""
    violations = check_source(source)
    assert not any(v.code == "CG005" for v in violations)


def test_cg005_disabled_by_config() -> None:
    """Проверь отключение правила CG005 через конфигурацию."""
    source = """
def check(items: list[int], bad: list[int]):
    for x in items:
        if x in bad:
            pass
"""
    cfg = Config(check_linear_in_loop=False)
    violations = check_source(source, config=cfg)
    assert not any(v.code == "CG005" for v in violations)


def test_cg006_index_and_count_in_loop() -> None:
    """Проверь вызовы O(N) методов .index() и .count() внутри цикла (CG006)."""
    source = """
def scan(items: tuple[int, ...], targets):
    for t in targets:
        pos = items.index(t)
        cnt = items.count(t)
"""
    violations = check_source(source)
    cg006 = [v for v in violations if v.code == "CG006"]
    assert len(cg006) == 2
    methods = {v.symbol for v in cg006}
    assert methods == {"index", "count"}


def test_cg006_remove_in_loop_on_list() -> None:
    """Проверь вызов .remove() на списке внутри цикла (CG006)."""
    source = """
def prune(candidates: list[int], to_remove: list[int]):
    for item in to_remove:
        candidates.remove(item)
"""
    violations = check_source(source)
    cg006 = [v for v in violations if v.code == "CG006"]
    assert len(cg006) == 1
    assert cg006[0].symbol == "remove"


def test_cg006_remove_in_loop_on_set_is_safe() -> None:
    """Убедись, что вызов .remove() на множестве set O(1) допустим."""
    source = """
def prune_set(active: set[int], to_remove: list[int]):
    for item in to_remove:
        active.remove(item)
"""
    violations = check_source(source)
    assert not any(v.code == "CG006" for v in violations)


def test_cg006_pop_zero_in_loop() -> None:
    """Проверь обнаружение .pop(0) как линейной операции внутри цикла (CG006)."""
    source = """
def drain(queue: list[int]):
    while queue:
        task = queue.pop(0)
"""
    violations = check_source(source)
    cg006 = [v for v in violations if v.code == "CG006"]
    assert len(cg006) == 1
    assert "pop(0)" in cg006[0].message


def test_cg006_pop_end_in_loop_is_safe() -> None:
    """Убедись, что .pop() без аргументов (O(1)) не триггерит CG006."""
    source = """
def drain_stack(stack: list[int]):
    while stack:
        task = stack.pop()
"""
    violations = check_source(source)
    assert not any(v.code == "CG006" for v in violations)


def test_cg006_insert_zero_in_loop() -> None:
    """Проверь обнаружение .insert(0, ...) внутри цикла (CG006)."""
    source = """
def build_reverse(items):
    res = []
    for x in items:
        res.insert(0, x)
"""
    violations = check_source(source)
    cg006 = [v for v in violations if v.code == "CG006"]
    assert len(cg006) == 1
    assert "insert(0, ...)" in cg006[0].message


def test_cg007_string_concat_in_loop() -> None:
    """Проверь фиксацию квадратичной конкатенации строк += в цикле (CG007)."""
    source = """
def join_items(items):
    s = ""
    for item in items:
        s += str(item)
"""
    violations = check_source(source)
    cg007 = [v for v in violations if v.code == "CG007"]
    assert len(cg007) == 1
    assert cg007[0].line == 5


def test_cg007_numeric_addition_in_loop_is_safe() -> None:
    """Убедись, что арифметическое сложение чисел += не считается конкатенацией."""
    source = """
def sum_values(items: list[int]):
    total = 0
    for x in items:
        total += x
"""
    violations = check_source(source)
    assert not any(v.code == "CG007" for v in violations)


def test_cg008_nested_comprehension() -> None:
    """Проверь фиксацию вложенных списковых включений [[... for ...] for ...] (CG008)."""
    source = """
def double_grid(rows, columns):
    return [[(row, col) for col in columns] for row in rows]
"""
    violations = check_source(source)
    cg008 = [v for v in violations if v.code == "CG008"]
    assert len(cg008) == 1
    assert "Independent iteration depth 2 exceeds limit of 1" in cg008[0].message


def test_cg008_child_collection_is_safe() -> None:
    """Обход каждой строки матрицы обрабатывает каждую ячейку один раз."""
    source = """
def flatten(matrix):
    return [cell for row in matrix for cell in row]
"""
    assert not any(v.code == "CG008" for v in check_source(source))


def test_cg008_single_comprehension_is_safe() -> None:
    """Убедись, что одномерный comprehension допустим."""
    source = """
def double_list(items):
    return [x * 2 for x in items]
"""
    violations = check_source(source)
    assert not any(v.code == "CG008" for v in violations)


def test_cg008_custom_threshold() -> None:
    """Проверь настраиваемый порог глубины включений."""
    source = """
def double_grid(rows, columns):
    return [[(row, col) for col in columns] for row in rows]
"""
    cfg = Config(max_comprehension_depth=2)
    violations = check_source(source, config=cfg)
    assert not any(v.code == "CG008" for v in violations)


def test_ru_language_messages() -> None:
    """Проверь генерацию понятных сообщений на русском языке."""
    source = """
def search(items: list[int], targets: list[int]):
    for t in targets:
        if t in items:
            pass
"""
    cfg = Config(lang="ru")
    violations = check_source(source, config=cfg)
    cg005 = [v for v in violations if v.code == "CG005"]
    assert len(cg005) == 1
    assert "Линейный поиск 'items'" in cg005[0].message
    assert "O(N×M)" in cg005[0].message



def algorithmic(source: str, **options) -> list:
    return [
        v for v in check_source(dedent(source), Config(**options))
        if v.code >= "CG005"
    ]


@pytest.mark.parametrize("size", [8, 9])
def test_membership_cutoff_for_literal_enums_and_range(size) -> None:
    enum_values = ", ".join(f"State.S{i}" for i in range(size))
    code = f"""
    def process(rows, ids: list[int]):
        states = ({enum_values})
        for row in rows:
            if row.state not in states:
                pass
        start, stop = 2, {size + 2}
        for item in range(start, stop):
            if item in ids:
                pass
    """
    assert [v.symbol for v in algorithmic(code)] == (["states", "ids"] if size == 9 else [])


@pytest.mark.parametrize("mutate", ["items.append(x)", "items.extend([x])", "items.insert(0, x)", "items += [x]"])
def test_empty_list_that_grows_is_already_unbounded_before_mutation(mutate) -> None:
    violations = algorithmic(f"""
    def collect(xs):
        items = []
        for x in xs:
            if x not in items:
                {mutate}
    """)
    assert [(v.code, v.loop_line) for v in violations if v.code == "CG005"] == [("CG005", 4)]


def test_rebindings_and_other_functions_do_not_supply_type_facts() -> None:
    assert not algorithmic("""
    def early(rows, guessed_list, text):
        for row in rows:
            if row in guessed_list:
                text += "x"
        guessed_list = []

    def other(rows, guessed_list):
        for row in rows:
            if row in guessed_list:
                pass

    def forget(rows, ids: list[int]):
        ids = load()
        for row in rows:
            if row in ids:
                pass
    """, strict=True)


def test_branch_join_keeps_only_shared_facts() -> None:
    violations = algorithmic("""
    def branch(rows, one: list, two: list, three: set, switch):
        if switch:
            common = one
            different = one
        else:
            common = two
            different = three
        for row in rows:
            if row in common or row in different:
                pass
    """)
    assert [(v.symbol, v.severity) for v in violations] == [("common", "error")]


def test_repetition_header_else_and_function_boundaries() -> None:
    violations = algorithmic("""
    def scan(rows, ids: list):
        for row in make_rows(0 in ids):
            for token in range(2):
                use(row in ids)
            def deferred():
                return row in ids
            callback = lambda: row in ids
        else:
            use(0 in ids)
        while current() in ids:
            break
        else:
            use(0 in ids)
    """)
    assert [(v.code, v.line, v.loop_line) for v in violations] == [
        ("CG005", 5, 3), ("CG005", 11, 11),
    ]


def test_abstract_sequence_warns_and_unrelated_methods_are_ignored() -> None:
    violations = algorithmic("""
    from collections import deque as Queue
    from typing import Sequence as Seq

    def scan(items: Seq[int], rows, progress, func, counts: dict):
        queue = Queue(rows)
        for row in rows:
            if row in items:
                pass
            items.index(row)
            queue.remove(row)
            queue.pop(0)
            queue.count(val=row)
            queue.index()
            queue.insert(0)
            counts.pop(0)
            progress.count()
            func.count(row)
    """)
    assert [(v.code, v.symbol, v.severity) for v in violations] == [
        ("CG005", "items", "warning"),
        ("CG006", "index", "warning"),
        ("CG006", "remove", "error"),
    ]


def test_string_accumulation_only_warns_when_value_carries_between_iterations() -> None:
    violations = algorithmic("""
    def render(rows):
        result = ""
        for row in rows:
            result += str(row)
        for row in rows:
            result += str(row)
            result = ""
        for row in rows:
            per_row = ""
            per_row += str(row)
    """)
    assert [(v.code, v.line, v.severity) for v in violations] == [("CG007", 5, "warning")]


def test_comprehensions_have_ordered_repetition_and_track_unpacking() -> None:
    violations = algorithmic("""
    def flatten(rows, ids: list, columns):
        first = [row for row in lookup(0 in ids)]
        second = [row for row in rows if row in ids]
        nested = [cell for _, row in rows for cell in row.children]
        fixed = [(row, i) for row in rows for i in range(8)]
        pairs = [(row, col) for row in rows for col in columns if col.id == row.id]
        budget = [(row, i) for row in rows for i in range(row.limit)]
    """)
    assert [(v.code, v.line, v.loop_line) for v in violations] == [
        ("CG005", 4, 4), ("CG008", 7, 7), ("CG008", 8, 8),
    ]


def test_next_only_warns_for_builtin_lookup_on_independent_source() -> None:
    violations = algorithmic("""
    def scan(shifts, users, iterator):
        for shift in shifts:
            yield next((u for u in users if u.id == shift.user_id), None)
            yield next((u for u in shift.users if u.id == shift.user_id), None)
            yield next(iterator, None)
    def shadow(shifts, users, next):
        for shift in shifts:
            yield next((u for u in users if u.id == shift.user_id), None)
    """)
    assert [(v.code, v.line, v.loop_line, v.severity) for v in violations] == [("CG009", 4, 3, "warning")]
    assert "first match" in violations[0].message


def test_rebuilt_index_warns_at_lookup_but_not_for_copies() -> None:
    violations = algorithmic("""
    def check(rows, ids, pairs, users):
        for row in rows:
            yield row.id in set(ids)
            yield dict(pairs)[row.id]
            yield {u.id: u for u in users}.get(row.id)
            yield row.id in {u.id for u in users}
            yield row.id in set(row.ids)
            yield dict(pairs)
            copy = set(ids)
            copy.add(row.id)
    """)
    assert [(v.code, v.line) for v in violations] == [("CG010", line) for line in (4, 5, 6, 7)]


def test_sort_warns_only_for_stable_input_and_key() -> None:
    violations = algorithmic("""
    def scan(shifts, users: list, changed: list, sort_key):
        for shift in shifts:
            yield sorted(users, key=sort_key)
            users.sort()
            yield sorted(shift.users)
            yield sorted(users, key=lambda u: distance(u, shift))
            yield sorted(changed)
            changed.append(shift)
    """)
    assert [(v.code, v.line) for v in violations] == [("CG011", 5)]


def test_sorted_invariant_input_warns_including_in_comprehensions() -> None:
    violations = algorithmic("""
    def scan(groups, rows, key):
        return [sorted(rows, key=key) for group in groups]
    """)
    assert [(v.code, v.line, v.loop_line) for v in violations] == [("CG011", 3, 3)]


def test_async_session_heuristic_is_opt_in_and_requires_item_dependency() -> None:
    source = """
    from sqlalchemy.ext.asyncio import AsyncSession as DbSession
    from sqlalchemy import select
    from app.db import UnitOfWork
    async def lookup(keys, session: "DbSession", uow: UnitOfWork, cache, func):
        async for record_id, row in keys:
            a = await session.get(Row, record_id)
            b = await uow.session.scalar(select(Row).where(Row.group == row.group))
            c = await cache.get(record_id)
            d = await session.execute(static_query)
            yield func.count(row)
    """
    assert not algorithmic(source)
    assert [(v.code, v.line, v.loop_line, v.severity) for v in algorithmic(source, check_n_plus_one=True)] == [
        ("CG012", 7, 6, "warning"), ("CG012", 8, 6, "warning"),
    ]




def test_comprehension_child_slices_and_mapping_views_are_safe() -> None:
    assert not algorithmic("""
    def check(rows, dictionaries, attachments):
        yield any(all(value is None for value in row[:-1]) for row in rows)
        yield [row for value in dictionaries for row in value.values()]
        yield [row for attachment in attachments for row in attachment.get("payload", {}).get("buttons", [])]
    """)


def test_sort_of_lookup_result_bound_in_filter_is_not_invariant() -> None:
    assert not algorithmic("""
    def check(paths):
        return {path: sorted(found) for path in paths if (found := scan(path))}
    """)


def test_sql_query_dependency_survives_an_assignment() -> None:
    violations = algorithmic("""
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy import select
    async def lookup(keys, session: AsyncSession):
        for key in keys:
            query = select(User).where(User.id == key)
            await session.execute(query)
            query = select(User)
            await session.execute(query)
    """, check_n_plus_one=True)
    assert [(v.code, v.line, v.loop_line) for v in violations] == [("CG012", 7, 5)]



def test_warn_loop_depth_resets_for_nested_functions_and_separate_helpers() -> None:
    source = dedent("""
        async def caller(rows):
            async for row in rows:
                def deferred():
                    for token in row.tokens:
                        use(token)

                helper(row)
                while active(row):
                    for value in (x for x in row.values):
                        use(value)

        def helper(row):
            for token in row.tokens:
                use(token)
    """)
    warnings = check_source(source, Config(warn_loop_depth=2))
    assert [(v.code, v.line, v.severity) for v in warnings if v.code in {"CG001", "CG013"}] == [
        ("CG013", 9, "warning"), ("CG001", 10, "error"),
    ]



def test_cg002_counts_nested_declaration_expressions_in_their_outer_scope() -> None:
    source = dedent("""
        def outer(ok):
            @decorator(1 if ok else 0)
            def inner(a=1 if ok else 0):
                return [
                    token for row in a for token in row if token and ok
                ]
            helper = lambda a=1 if ok else 0: a if ok else (1 if a else 0)
            return inner
    """)
    results = [v for v in check_source(source, Config(max_complexity=1)) if v.code == "CG002"]
    assert [(v.symbol, v.line) for v in results] == [("outer", 2), ("inner", 4), ("<lambda>", 8)]
    assert [v.message.split(" complexity of ")[1].split()[0] for v in results] == ["4", "5", "3"]


def test_cg002_counts_tested_match_alternatives_and_guards() -> None:
    results = check_source(dedent("""
        def route(value, ok, ready):
            match value:
                case 1 | 2 if ok and ready:
                    return 1
                case [3 | 4]:
                    return 2
                case _:
                    return 0
    """), Config(max_complexity=6))
    assert [(v.symbol, v.message) for v in results if v.code == "CG002"] == [
        ("route", "Function 'route' has cyclomatic complexity of 7 (limit: 6)"),
    ]


def call_rules(source: str, **options) -> list:
    return [
        v for v in check_source(dedent(source), Config(**options), "orders.py")
        if v.code in {"CG014", "CG015"}
    ]


def test_call_loop_chain_uses_deepest_path_and_does_not_add_adjacent_loops() -> None:
    results = call_rules("""
        def lookup(items):
            for item in items:
                while item:
                    break
            for other in items:
                send(other)
        def shallow(items):
            for item in items:
                send(item)
        def collect(items):
            shallow(items)
            lookup(items)
        def orders(batches):
            for batch in batches:
                collect(batch)
    """, call_loops="file")
    assert len(results) == 1
    assert (results[0].code, results[0].line, results[0].loop_line, results[0].severity, results[0].depth) == (
        "CG014", 16, 15, "warning", 3,
    )
    assert results[0].call_chain == ("Loop orders.py:15", "collect()", "lookup()", "Loop orders.py:4")


def test_call_resolver_links_closures_aliases_and_methods_but_ignores_shadowing() -> None:
    results = call_rules("""
        def outer(data, unknown):
            def scan(values):
                for val in values:
                    yield_result(val)
            def closure(values):
                scan(values)
            alias = closure
            for row in data:
                alias(row)
                unknown.scan(row)
        class Processor:
            def scan(self, rows):
                for row in rows:
                    yield_result(row)
            def run(self, batches):
                for batch in batches:
                    self.scan(batch)
                    Processor.scan(self, batch)
            @classmethod
            def class_scan(cls, rows):
                for row in rows:
                    yield_result(row)
            @classmethod
            def run_class(cls, batches):
                for batch in batches:
                    cls.class_scan(batch)
        def no_guess(data, scan, Processor):
            for row in data:
                scan(row)
                Processor.scan(row)
        def rebound(data):
            def scan(values):
                for val in values:
                    yield_result(val)
            scan = custom()
            for row in data:
                scan(row)
    """, call_loops="file", warn_loop_depth=2)
    assert [(v.symbol, v.depth) for v in results] == [
        ("alias", 2), ("self.scan", 2), ("Processor.scan", 2), ("cls.class_scan", 2),
    ]


def test_recursive_calls_stop_when_a_definition_repeats() -> None:
    results = call_rules("""
        def a(items):
            for item in items:
                a(item)
                b(item)
        def b(items):
            for item in items:
                a(item)
        def wrapper(items):
            for item in items:
                a(item)
    """, call_loops="file")
    assert [(v.symbol, v.depth, v.call_chain) for v in results] == [
        ("a", 3, ("Loop orders.py:10", "a()", "b()", "Loop orders.py:7")),
    ]


def test_calls_in_loop_test_sources_else_and_unused_bodies() -> None:
    results = call_rules("""
        def a(values):
            for value in values:
                use(value)
        def process(items):
            for x in a(items):
                pass
            else:
                a(items)
            while a(items):
                break
            for group in items:
                for x in a(group):
                    def deferred():
                        a(x)
                else:
                    a(group)
    """, call_loops="file", warn_loop_depth=2)
    assert [(v.symbol, v.line, v.depth) for v in results] == [
        ("a", 10, 2), ("a", 13, 2), ("a", 17, 2),
    ]


def test_generators_and_async_functions_only_contribute_when_consumed() -> None:
    results = call_rules("""
        async def task(items):
            for item in items:
                use(item)
        def gen(items):
            for item in items:
                yield item
        async def agen(items):
            for item in items:
                yield item
        async def run(batches):
            for batch in batches:
                task(batch)
                gen(batch)
                agen(batch)
                await task(batch)
                list(gen(batch))
                for item in gen(batch):
                    use(item)
                async for item in agen(batch):
                    use(item)
                pending = task(batch)
                await pending
        def not_builtin(list, batches):
            for batch in batches:
                list(gen(batch))
    """, call_loops="file", warn_loop_depth=2)
    assert [(v.symbol, v.line) for v in results] == [
        ("task", 16), ("gen", 17), ("gen", 18), ("agen", 20), ("pending", 23),
    ]


def test_combined_complexity_counts_only_called_nested_definitions_once() -> None:
    source = """
        def outer(flag):
            def first(a):
                if a:
                    return a if flag else False
            second = lambda a: a if a else (1 if flag else 0)
            def unused(a):
                return a if a and flag else 0
            call = second
            if flag:
                first(flag)
                call(flag)
                first(flag)
                standalone(flag)
        def standalone(a):
            if a:
                return a if a > 1 else False
    """
    assert not call_rules(source)
    result = call_rules(source, max_complexity=0, max_combined_complexity=3)
    assert len(result) == 1
    assert (result[0].code, result[0].symbol, result[0].severity) == ("CG015", "outer", "warning")
    assert "combined complexity 6" in result[0].message
    assert "Local complexity 2. Nested contributions: first +2, <lambda> +2" in result[0].message


def test_combined_complexity_deduplicates_diamond_and_mutual_recursion() -> None:
    results = call_rules("""
        def outer(flag):
            def shared(a):
                if a:
                    left(a)
            def left(a):
                shared(a)
            def right(a):
                shared(a)
            def shadowed(a):
                if a:
                    return 1 if flag else 0
            def invoke(shadowed):
                shadowed(flag)
            invoke(custom)
            left(flag)
            right(flag)
    """, max_complexity=0, max_combined_complexity=1)
    assert [(v.symbol, v.code) for v in results] == [("outer", "CG015")]
    assert "combined complexity 2" in results[0].message
    assert results[0].message.endswith("shared +1")




def test_asyncio_schedulers_count_known_coroutines_for_both_rules() -> None:
    results = call_rules("""
        import asyncio as aio
        from asyncio import gather as together, TaskGroup as Group

        async def run(batches, arbitrary):
            async def work(items):
                for item in items:
                    if item:
                        use(item)
            for batch in batches:
                work(batch)
                await together(work(batch), work(batch))
                aio.create_task(coro=work(batch))
                async with Group() as group:
                    group.create_task(work(batch))
                group.create_task(work(batch))
                arbitrary.create_task(work(batch))

        async def shadow(aio, batches):
            async def work(items):
                for item in items:
                    use(item)
            for batch in batches:
                aio.create_task(work(batch))
    """, call_loops="file", warn_loop_depth=2, max_complexity=0, max_combined_complexity=3)
    assert [(v.code, v.symbol, v.line) for v in results] == [
        ("CG015", "run", 5),
        ("CG014", "work", 12), ("CG014", "work", 12),
        ("CG014", "work", 13), ("CG014", "work", 15),
    ]
    assert "combined complexity 4" in results[0].message
    assert results[0].message.endswith("work +2")



def test_dynamic_method_writes_and_comprehension_walrus_do_not_guess_loop_targets() -> None:
    assert not call_rules("""
        def lookup(rows):
            for row in rows:
                use(row)
        class Processor:
            def __init__(self, custom):
                self.scan = custom
            def scan(self, rows):
                for row in rows:
                    use(row)
            def run(self, groups):
                for group in groups:
                    self.scan(group)
        class Patcher:
            def scan(self, rows):
                for row in rows:
                    use(row)
            def run(self, groups):
                for group in groups:
                    self.scan(group)
        Patcher.scan = external_function
        def run(groups, choose):
            selected = [group for group in groups if (lookup := choose(group))]
            for group in selected:
                lookup(group)
    """, call_loops="file", warn_loop_depth=2)



def test_call_depth_conservatively_separates_services_alternatives_and_scheduling() -> None:
    results = call_rules("""
        from asyncio import create_task
        async def nested(rows):
            for row in rows:
                for cell in row:
                    use(cell)
        async def server(rows, enabled):
            while True:
                await nested(rows)
            for batch in rows:
                create_task(nested(batch))
                if enabled:
                    await nested(batch)
            for batch in rows:
                while True:
                    await nested(batch)
        def transit(rows):
            for row in rows:
                recursive(row)
        def recursive(rows):
            for row in rows:
                for cell in row:
                    transit(cell)
    """, call_loops="file", block_call_depth=True)
    by_line = {v.line: (v.depth, v.severity) for v in results}
    assert by_line == {
        9: (3, "warning"), 11: (3, "warning"), 13: (3, "warning"),
        16: (3, "error"), 19: (3, "warning"), 23: (3, "warning"),
    }


def test_three_nested_definitions_have_no_cost_until_they_branch() -> None:
    from complexity_guard._metrics import function_metrics
    import ast

    source = dedent("""
        def outer(flag):
            def first():
                def second():
                    def third():
                        return 1
                    return third()
                return second()
            return first()
    """)
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    assert [(node.name, function_metrics(node)[0]) for node in functions] == [
        ("outer", 1), ("first", 1), ("second", 1), ("third", 1),
    ]
    baseline = Config(max_complexity=1, max_combined_complexity=1, block_combined_complexity=True)
    assert not check_source(source, baseline)

    with_branches = (
        source.replace("return 1", "return 1 if flag else 0")
        .replace("return third()", "return third() if flag else 0")
        .replace("return second()", "return second() if flag else 0")
    )
    findings = check_source(with_branches, baseline)
    assert [(v.code, v.symbol) for v in findings if v.code == "CG002"] == [
        ("CG002", "first"), ("CG002", "second"), ("CG002", "third"),
    ]
    outer = next(v for v in findings if v.code == "CG015" and v.symbol == "outer")
    assert outer.severity == "error"
    assert "combined complexity 4" in outer.message


def test_sqlalchemy_reads_follow_factories_self_and_argument_substitution() -> None:
    violations = algorithmic("""
        from sqlalchemy import select as read, insert, text
        from sqlalchemy.ext.asyncio import AsyncSession as Db, async_sessionmaker as Factory
        from sqlalchemy.orm import sessionmaker

        class Repo:
            def __init__(self, session: Db):
                self._session = session
            async def scan(self, key):
                stmt = read(User).join(Group).where(User.id == key).options(option)
                return await self._session.stream_scalars(stmt)

        async def read_one(key, client: Db):
            return await client.get_one(User, key)
        async def intermediate(value, *, client: Db):
            return await read_one(client=client, key=value)
        async def owner(keys, groups, arbitrary):
            factory = Factory(engine)
            async with factory() as conn:
                alias = conn
                for item in keys:
                    await intermediate(item.id, client=alias)
                    conn.get(User, item.id)
                    await conn.execute(insert(User).values(id=item.id))
                    await conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": item.id})
                    await arbitrary.execute(read(User).where(User.id == item.id))
                    await conn.execute(read(User), {"id": item.id})
                    await conn.refresh(item)
            sync = sessionmaker(engine)()
            for item in keys:
                sync.scalar(read(User).where(User.id == item.id))
    """, check_n_plus_one=True)
    reads = [v for v in violations if v.code == "CG012"]
    assert [v.symbol for v in reads] == ["client.get_one", "conn.execute", "conn.refresh", "sync.scalar"]
    assert reads[0].call_chain[1:3] == ("intermediate()", "read_one()")
    assert all(v.severity == "warning" and v.reason == "argument-depends-on-loop-item" for v in reads)


def test_sqlalchemy_batched_and_fixed_small_iterables_are_exempt() -> None:
    diagnostics = algorithmic("""
        from itertools import batched as chunks
        from sqlalchemy import select
        from sqlalchemy.orm import Session
        def loads(rows, session: Session):
            for batch in chunks(rows, 50):
                session.execute(select(User).where(User.id.in_(batch)))
                for row in batch:
                    session.get(User, row.id)
            for i in range(8):
                session.get(User, i)
    """, check_n_plus_one=True)
    assert [(v.symbol, v.loop_line) for v in diagnostics if v.code == "CG012"] == [("session.get", 8)]




def test_sqlalchemy_repo_session_requires_typed_unit_of_work_and_repository() -> None:
    violations = algorithmic("""
        from app.core.db import UnitOfWork
        from sqlalchemy.ext.asyncio import AsyncSession

        class Repo:
            def __init__(self, session: AsyncSession):
                self._session = session
            async def find(self, key):
                return await self._session.get(User, key)

        async def caller(keys, uow: UnitOfWork, unknown):
            repo = uow.get_repo(Repo)
            for key in keys:
                await repo.find(key)
                await uow.get_repo(Repo).find(key)
                await unknown.get_repo(Repo).find(key)
    """, check_n_plus_one=True)
    reads = [v for v in violations if v.code == "CG012"]
    assert [(v.line, v.symbol) for v in reads] == [(14, "self._session.get"), (15, "self._session.get")]
    assert all(v.call_chain[1] == "find()" for v in reads)


def test_sqlalchemy_does_not_count_fixed_queries_redis_or_finite_branches() -> None:
    diagnostics = algorithmic("""
        from sqlalchemy import select, func
        from sqlalchemy.orm import Session
        from redis import Redis
        MAPPINGS = {1: "a", 2: "b"}

        def run(rows, session: Session, redis: Redis, flag):
            for row in rows:
                fixed = select(User).where(User.id == 1)
                session.execute(fixed)
                redis.get(row.id)
                MAPPINGS.get(row.id)
                session.execute(select(func.pg_advisory_xact_lock(row.id)))
                session.execute(select(User).where(User.id == row.id))
            channels = ("one", "two") if flag else ("two", "one")
            for channel in channels:
                session.get(User, channel)
            for key, value in MAPPINGS.items():
                session.get(User, key)
            remaining = 20
            while remaining:
                constant = select(User).where(User.id == 1)
                session.execute(constant)
                remaining -= 1
                session.get(User, remaining)
    """, check_n_plus_one=True)
    assert [(v.symbol, v.line) for v in diagnostics if v.code == "CG012"] == [
        ("session.execute", 14), ("session.get", 25),
    ]


def test_runtime_sql_distinguishes_roundtrips_and_materialization() -> None:
    diagnostics = algorithmic("""
        from sqlalchemy import insert as make_insert, select, func
        from sqlalchemy.ext.asyncio import AsyncSession

        async def run(rows, session: AsyncSession, other):
            stmt = make_insert(User)
            for row in rows:
                await session.execute(stmt, {"name": row.name})
                await session.flush()
                session.add(row)
                await other.flush()
            await session.execute(stmt, [{"name": row.name} for row in rows])
            result = await session.execute(select(User))
            result.scalars().unique().all()
            (await session.scalars(select(User).limit(10))).all()
            (await session.scalars(select(User).fetch(10))).all()
            (await session.scalars(select(User).limit(10).limit(None))).all()
            (await session.scalars(select(func.count(User.id)))).all()
            (await session.scalars(select(func.count(User.id)).group_by(User.id))).all()
            (await session.scalars(select(User))).first()
            stream = await session.stream_scalars(select(User))
            async for row in stream:
                use(row)
    """, check_runtime_costs=True)
    findings = [(v.code, v.line, v.severity) for v in diagnostics if v.code in {"CG016", "CG017"}]
    assert findings == [
        ("CG016", 8, "warning"), ("CG016", 9, "warning"),
        ("CG017", 14, "warning"), ("CG017", 17, "warning"), ("CG017", 19, "warning"),
    ]


def test_runtime_async_distinguishes_blocking_work_and_unbounded_task_creation() -> None:
    diagnostics = algorithmic("""
        import asyncio as aio
        from subprocess import run as invoke
        from time import sleep as pause
        from itertools import batched

        async def run(items, concurrency: int):
            def from_thread():
                pause(1)
            await aio.to_thread(invoke, ["worker"])
            invoke(["worker"])
            await aio.gather(*(process(row) for row in items))
            await aio.gather(process(items[0]), process(items[1]))
            for batch in batched(items, 4):
                await aio.gather(*(process(row) for row in batch))
            await aio.gather(*(process(row) for row in items[:4]))
            n_workers = min(concurrency, len(items))
            workers = [aio.create_task(worker()) for _ in range(n_workers)]
            for row in items:
                await aio.create_task(process(row))
                aio.create_task(process(row))
            async with aio.TaskGroup() as group:
                for row in items:
                    group.create_task(process(row))
            coroutines = [process(row) for row in items]
            await aio.gather(*coroutines)
    """, check_runtime_costs=True)
    assert [(v.code, v.line) for v in diagnostics if v.code in {"CG018", "CG019"}] == [
        ("CG018", 11), ("CG019", 12), ("CG019", 21), ("CG019", 24), ("CG019", 26),
    ]


def test_runtime_warns_about_only_known_repeated_work() -> None:
    diagnostics = algorithmic("""
        import json as wire
        from json import dumps as encode

        def run(rows, prices: list[int], payload, model):
            equivalents = prices
            for row in rows:
                publish(sum(prices))
            for row in rows:
                equivalents.append(row.price)
                publish(sum(prices))
            for row in rows:
                publish(max(row.price, row.discount))
            wire.loads(encode(payload))
            wire.dumps(model.model_dump_json())
            encode(model.model_dump())
            def local(encode):
                return wire.loads(encode(payload))
    """, check_runtime_costs=True)
    assert [(v.code, v.line) for v in diagnostics if v.code in {"CG020", "CG021"}] == [
        ("CG020", 8), ("CG021", 14), ("CG021", 15),
    ]
