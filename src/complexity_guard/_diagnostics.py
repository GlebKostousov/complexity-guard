"""Сообщения и подавления правил Complexity Guard."""

import ast
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
import re
import tokenize


_MESSAGES = {
    "ru": {
        "CG001": "Глубина вложенных циклов {depth} превышает максимум {limit}. Проверьте, можно ли заменить повторный поиск индексом",
        "CG002": "Функция '{name}' имеет цикломатическую сложность {complexity} (лимит: {limit})",
        "CG003": "Функция '{name}' содержит {branches} ветвлений (лимит: {limit})",
        "CG004": "Функция '{name}' содержит {returns} точек выхода return (лимит: {limit})",
        "CG005": "Линейный поиск '{target}' через '{operator}' может дать O(N×M). Для проверки принадлежности подготовьте set или dict перед циклом",
        "CG006": "Метод '{method}' на '{target}' может дать O(N×M). {advice}",
        "CG007": "Накопление строки '{target} += ...' может повторно копировать накопленный текст. Собирайте части в список и соедините через ''.join(...)",
        "CG008": "Глубина независимых обходов {depth} выше лимита {limit}. Перебор пар может дать O(N×M). Для поиска совпадений подготовьте индекс",
        "CG009": "'next' повторно просматривает '{target}' и может дать O(N×M). Постройте индекс до цикла, сохраняя первое совпадение для каждого ключа",
        "CG010": "Индекс '{target}' строится при каждом обращении, что может дать O(N×M). Постройте его до цикла",
        "CG011": "Повторная сортировка '{target}' может дать O(N×M log M). Проверьте, можно ли один раз отсортировать данные до цикла",
        "CG012": "'{target}' может выполнять запрос к БД на каждый элемент. Проверьте, можно ли загрузить данные одним запросом или пакетами",
        "CG013": "Вложенный цикл глубины {depth}. Проверьте объём повторного обхода или укажите причину в отметке reviewed-loop",
        "CG014": "Возможна вложенность {depth}. {chain}",
        "CG015": "Сложность '{name}' с вызываемыми вложенными функциями {combined} (лимит: {limit}). Локально {local}. Вклад вложенных функций: {contributions}",
        "CG016": "'{target}' может писать в БД на каждой итерации. Проверьте пакетную запись или перенос flush за цикл",
        "CG017": "'{target}' загружает весь результат SELECT без видимой границы числа строк. Проверьте пагинацию или потоковое чтение",
        "CG018": "'{target}' может блокировать цикл событий. Проверьте асинхронный API или вынесите работу в поток",
        "CG019": "'{target}' может запускать задачи по размеру входных данных. Проверьте ограничение числа одновременно созданных задач",
        "CG020": "'{target}' повторно обходит неизменный контейнер. Проверьте, можно ли выполнить вычисление до цикла",
        "CG021": "'{target}' выполняет два преобразования JSON подряд. Проверьте, можно ли использовать одно",
        "CG022": "Отметка '{target}' больше не совпадает с результатом полной проверки",
    },
    "en": {
        "CG001": "Loop nesting depth {depth} exceeds limit of {limit}. Consider replacing repeated searches with an index",
        "CG002": "Function '{name}' has cyclomatic complexity of {complexity} (limit: {limit})",
        "CG003": "Function '{name}' has {branches} branches (limit: {limit})",
        "CG004": "Function '{name}' has {returns} returns (limit: {limit})",
        "CG005": "Linear search '{target}' with '{operator}' can cost O(N×M). Build a set or dict before the loop for membership checks",
        "CG006": "Method '{method}' on '{target}' can cost O(N×M). {advice}",
        "CG007": "String accumulation '{target} += ...' can repeatedly copy earlier text. Collect parts and use ''.join(...)",
        "CG008": "Independent iteration depth {depth} exceeds limit of {limit}. Comparing all pairs can cost O(N×M). Build an index for lookups",
        "CG009": "'next' rescans '{target}' and can cost O(N×M). Build an index before the loop and preserve the first match for each key",
        "CG010": "Index '{target}' is rebuilt at each lookup and can cost O(N×M). Build it before the loop",
        "CG011": "Repeated sorting of '{target}' can cost O(N×M log M). Check whether the data can be sorted once before the loop",
        "CG012": "'{target}' can issue a database query per item. Consider fetching the data in a single query or in batches",
        "CG013": "Nested loop at depth {depth}. Check the repeated work or document the reason with a reviewed-loop comment",
        "CG014": "Possible loop nesting depth {depth}. {chain}",
        "CG015": "Function '{name}' and its called nested functions have combined complexity {combined} (limit: {limit}). Local complexity {local}. Nested contributions: {contributions}",
        "CG016": "'{target}' can write to the database on every iteration. Consider a batch write or flushing after the loop",
        "CG017": "'{target}' loads all SELECT results without a visible row bound. Consider pagination or streaming consumption",
        "CG018": "'{target}' can block the event loop. Consider an async API or moving the work into a thread",
        "CG019": "'{target}' may schedule a task per input element. Check that the number of tasks created concurrently is bounded",
        "CG020": "'{target}' repeatedly scans an unchanged container. Consider computing the value before the loop",
        "CG021": "'{target}' performs two consecutive JSON conversions. Check whether one is sufficient",
        "CG022": "The '{target}' annotation no longer matches a finding in a full scan",
    },
}
_LOOP_LOCATION = {"ru": "Строка внешнего цикла: {line}.", "en": "Outer loop at line {line}."}
_ADVICE = {
    "ru": {
        "index": "Подготовьте словарь значений и первых позиций до цикла",
        "count": "Посчитайте частоты до цикла через Counter",
        "remove": "Соберите удаляемые значения в set и отфильтруйте коллекцию одним проходом",
        "end": "Для операций в начале очереди используйте deque",
    },
    "en": {
        "index": "Build a lookup with each value's first position before the loop",
        "count": "Precompute frequencies with Counter before the loop",
        "remove": "Collect removals in a set and filter the collection in one pass",
        "end": "Use deque for operations at the front of a queue",
    },
}
_NOQA = re.compile(r"^#\s*noqa\b(?:\s*:\s*([a-z0-9_]+(?:\s*,\s*[a-z0-9_]+)*))?", re.IGNORECASE)

_REVIEWED_LOOP = re.compile(r"^#\s*complexity-guard:\s*reviewed-loop\s+[-–—]\s+(.+)$")
_REVIEWED_CALL = re.compile(
    r"^#\s*complexity-guard:\s*reviewed-call\s+([\w.]+|<lambda>)\s+depth=([0-9]{1,6})\s+[-–—]\s+(.+)$"
)
_ACCEPTED_CALL = re.compile(
    r"^#\s*complexity-guard:\s*accepted-call\s+([\w.]+|<lambda>)\s+"
    r"depth=([1-9][0-9]{0,5})\s+path=([0-9a-f]{20})\s+[-–—]\s+(.+)$"
)
_PATH_ITEM = r"[1-9][0-9]{0,5}:[0-9a-f]{20}"
_ACCEPTED_PATHS = re.compile(
    r"^#\s*complexity-guard:\s*accepted-call\s+([\w.]+|<lambda>)\s+"
    rf"paths=({_PATH_ITEM}(?:,{_PATH_ITEM})*)\s+[-–—]\s+(.+)$"
)
_REASON_WORD = re.compile(r"[^\W\d_]{3,}")
_PLACEHOLDERS = frozenset({
    "todo", "tbd", "fixme", "reason", "reviewed", "loop", "ok", "okay", "yes", "just",
    "needed", "necessary", "here", "suppress", "warning", "approved", "fine", "because",
    "причина", "причину", "пример", "здесь", "указать", "проверено", "одобрено", "окей",
    "нужно", "надо", "необходимо", "потом", "пока", "так", "это", "просто", "почему",
    "потому", "что", "цикл", "вложенный", "отключить", "предупреждение", "шум", "лишний",
})


@dataclass(frozen=True)
class AcceptedCall:
    """Проверенные маршруты одного вызова."""

    column: int
    name: str
    paths: frozenset[tuple[int, str]]

    def matches(self, depth: int, token: str | None) -> bool:
        return token is not None and (depth, token) in self.paths


@dataclass(frozen=True)
class Violation:
    """Результат проверки с координатами операции и внешнего цикла."""

    code: str
    line: int
    column: int
    message: str
    symbol: str
    loop_line: int | None = None
    severity: str = "error"
    depth: int | None = None
    call_chain: tuple[str, ...] = ()
    reason: str | None = None
    path_token: str | None = None

    def format(self, file_path: str | Path) -> str:
        prefix = "warning: " if self.severity == "warning" else ""
        return f"{file_path}:{self.line}:{self.column}: {self.code} {prefix}{self.message}"


def display(node: ast.AST) -> str:
    """Подписать выражение только для найденного нарушения."""
    label = ast.unparse(node)
    return label if len(label) <= 100 else label[:97] + "..."


def parse_comments(
    source: str, review_loops: bool, review_calls: bool = False,
) -> tuple[dict[int, set[str]], dict[int, int], dict[int, tuple[int, str, int]], dict[int, AcceptedCall]]:
    """Собрать noqa и отметки проверки из комментариев."""
    suppressions: dict[int, set[str]] = {}
    reviewed: dict[int, int] = {}
    reviewed_calls: dict[int, tuple[int, str, int]] = {}
    accepted_calls: dict[int, AcceptedCall] = {}
    call_comments = review_calls and ("reviewed-call" in source or "accepted-call" in source)
    if (
        "noqa" not in source.lower() and not (review_loops and "reviewed-loop" in source)
        and not call_comments
    ):
        return suppressions, reviewed, reviewed_calls, accepted_calls
    lines = source.splitlines() if call_comments else []
    try:
        for token in tokenize.generate_tokens(StringIO(source).readline):
            if token.type != tokenize.COMMENT:
                continue
            line, column = token.start
            if match := _NOQA.match(token.string):
                suppressions[line] = (
                    {code.strip().upper() for code in match[1].split(",")}
                    if match[1] else {"*"}
                )
            if token.line[:column].strip():
                continue
            if review_loops and (match := _REVIEWED_LOOP.fullmatch(token.string)) and meaningful_reason(match[1]):
                reviewed[line] = column
            if lines and line < len(lines) and column == len(lines[line]) - len(lines[line].lstrip()):
                if (match := _REVIEWED_CALL.fullmatch(token.string)) and meaningful_reason(match[3]):
                    reviewed_calls[line] = column, match[1], int(match[2])
                if entry := parse_accepted_call(token.string, column):
                    accepted_calls[line] = entry
    except (tokenize.TokenError, SyntaxError):
        pass
    return suppressions, reviewed, reviewed_calls, accepted_calls


def parse_accepted_call(comment: str, column: int) -> AcceptedCall | None:
    if match := _ACCEPTED_CALL.fullmatch(comment):
        name, depth, token, reason = match.groups()
        items = [(int(depth), token)]
    elif match := _ACCEPTED_PATHS.fullmatch(comment):
        name, paths, reason = match.groups()
        pairs = (item.split(":", 1) for item in paths.split(","))
        items = [(int(depth), token) for depth, token in pairs]
    else:
        return None
    reviewed = frozenset(items)
    if len(reviewed) == len(items) and all(depth >= 3 for depth, _ in items) and meaningful_reason(reason):
        return AcceptedCall(column, name, reviewed)
    return None


def meaningful_reason(reason: str) -> bool:
    words = _REASON_WORD.findall(reason.casefold())
    if not words or words[0] in {"todo", "tbd", "fixme", "потом"}:
        return False
    specific = set(words) - _PLACEHOLDERS
    return len(specific) >= 2 and sum(map(len, specific)) >= 8


def suppressed(code: str, line: int, suppressions: dict[int, set[str]], header: list[int] | None = None) -> bool:
    return any(
        tags.intersection({"*", "COMPLEXITY", code})
        for candidate in (line, *(header or ()))
        if (tags := suppressions.get(candidate))
    )


def message(lang: str, code: str, loop_line: int | None = None, **data: object) -> str:
    if lang not in _MESSAGES:
        lang = "en"
    if (advice := data.get("advice")) is not None:
        data["advice"] = _ADVICE[lang][advice]
    if code == "CG014" and data.get("proven"):
        template = "Подтверждена вложенность {depth}. {chain}" if lang == "ru" else "Confirmed loop nesting depth {depth}. {chain}"
    else:
        template = _MESSAGES[lang][code]
    text = template.format(**data)
    if loop_line is not None:
        return f"{text}. {_LOOP_LOCATION[lang].format(line=loop_line)}"
    return text
