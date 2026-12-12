"""Тесты для интерфейса командной строки complexity-guard."""

import json
from pathlib import Path

from complexity_guard.cli import run


def test_runtime_checks_are_opt_in_and_respect_warning_threshold(tmp_path, capsys) -> None:
    source = tmp_path / "async_app.py"
    source.write_text("import time\nasync def refresh():\n    time.sleep(2)\n", encoding="utf-8")
    config = tmp_path / "pyproject.toml"
    config.write_text("[tool.complexity-guard]\n", encoding="utf-8")
    args = ["--config", str(config), "--format=json", str(source)]
    assert run(args) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert run(args + ["--check-runtime-costs"]) == 0
    assert [row["code"] for row in json.loads(capsys.readouterr().out)] == ["CG018"]
    config.write_text("[tool.complexity-guard]\ncheck-runtime-costs=true\n", encoding="utf-8")
    assert run(args + ["--fail-on=warning"]) == 1
    assert [row["severity"] for row in json.loads(capsys.readouterr().out)] == ["warning"]
    assert run(args + ["--no-check-runtime-costs", "--fail-on=warning"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_cli_clean_file_returns_zero(tmp_path: Path, capsys) -> None:
    """Проверь возврат кода 0 и сообщения об успехе при проверке чистого файла."""
    file = tmp_path / "clean.py"
    file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    code = run([str(file)])
    assert code == 0
    captured = capsys.readouterr()
    assert "No violations found" in captured.err


def test_cli_violation_returns_one(tmp_path: Path, capsys) -> None:
    """Проверь возврат кода 1 и вывод ошибки при обнаружении нарушения."""
    file = tmp_path / "dirty.py"
    file.write_text(
        """
def triple_loop(x):
    for a in x:
        for b in a:
            for c in b:
                pass
""",
        encoding="utf-8",
    )

    code = run([str(file)])
    assert code == 1
    captured = capsys.readouterr()
    assert "CG001" in captured.out
    assert "Loop nesting depth 3 exceeds limit of 2" in captured.out
    assert "Found 1 violation" in captured.err


def test_cli_lang_ru(tmp_path: Path, capsys) -> None:
    """Проверь локализованный вывод на русском языке при флаге --lang=ru."""
    file = tmp_path / "dirty.py"
    file.write_text(
        """
def triple_loop(x):
    for a in x:
        for b in a:
            for c in b:
                pass
""",
        encoding="utf-8",
    )

    code = run(["--lang=ru", str(file)])
    assert code == 1
    captured = capsys.readouterr()
    assert "CG001" in captured.out
    assert "Глубина вложенных циклов 3 превышает максимум 2" in captured.out
    assert "Найдено нарушений: 1" in captured.err


def test_cli_format_json(tmp_path: Path, capsys) -> None:
    """Проверь сериализацию нарушений в формат JSON при ключе --format=json."""
    file = tmp_path / "dirty.py"
    file.write_text(
        """
def triple_loop(x):
    for a in x:
        for b in a:
            for c in b:
                pass
""",
        encoding="utf-8",
    )

    code = run(["--format=json", str(file)])
    assert code == 1
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert len(data) == 1
    assert data[0]["code"] == "CG001"
    assert data[0]["line"] == 5


def test_cli_format_github(tmp_path: Path, capsys) -> None:
    """Проверь вывод в формате команд аннотаций GitHub Actions."""
    file = tmp_path / "dirty.py"
    file.write_text(
        """
def triple_loop(x):
    for a in x:
        for b in a:
            for c in b:
                pass
""",
        encoding="utf-8",
    )

    code = run(["--format=github", str(file)])
    assert code == 1
    captured = capsys.readouterr()
    assert "::error file=" in captured.out
    assert "CG001" in captured.out


def test_cli_exclude_flag(tmp_path: Path, capsys) -> None:
    """Проверь пропуск файлов, попадающих под шаблон исключения --exclude."""
    ignored_dir = tmp_path / "ignored"
    ignored_dir.mkdir()
    file = ignored_dir / "bad.py"
    file.write_text(
        """
def triple(x):
    for a in x:
        for b in a:
            for c in b:
                pass
""",
        encoding="utf-8",
    )

    code = run(["--exclude=ignored", str(tmp_path)])
    assert code == 0
    captured = capsys.readouterr()
    assert "No violations found" in captured.err


def test_cli_quiet_mode(tmp_path: Path, capsys) -> None:
    """Проверь подавление итоговой сводки в тихом режиме -q/--quiet."""
    file = tmp_path / "clean.py"
    file.write_text("x = 1\n", encoding="utf-8")

    code = run(["-q", str(file)])
    assert code == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_cli_flags_disable_new_rules(tmp_path: Path, capsys) -> None:
    """Проверь отключение новых правил через CLI флаги."""
    file = tmp_path / "checks.py"
    file.write_text(
        """
def process(items: list[int], targets: list[int]):
    s = ""
    for x in items:
        if x in targets:
            items.index(x)
            s += "a"
    grid = [[val for val in row] for row in items]
""",
        encoding="utf-8",
    )

    # All enabled by default -> triggers violations
    code_default = run([str(file)])
    assert code_default == 1

    # Disable all new rules via flags
    code_disabled = run([
        "--no-linear-in-loop",
        "--no-quadratic-methods",
        "--no-string-concat",
        "--max-comprehension-depth=2",
        str(file),
    ])
    assert code_disabled == 0



def test_warning_output_and_fail_threshold(tmp_path, capsys) -> None:
    file = tmp_path / "sort.py"
    file.write_text("for handle in handles:\n    yield_result(sorted(rows))\n", encoding="utf-8")

    assert run(["--quiet", str(file)]) == 0
    captured = capsys.readouterr()
    assert ":2:18: CG011 warning:" in captured.out
    assert captured.err == ""

    assert run(["--fail-on=warning", "--format=json", str(file)]) == 1
    data = json.loads(capsys.readouterr().out)
    assert [(v["code"], v["severity"], v["loop_line"], v["symbol"]) for v in data] == [
        ("CG011", "warning", 1, "sorted(rows)"),
    ]
    assert run(["--format=github", str(file)]) == 0
    assert capsys.readouterr().out.startswith("::warning file=")


def test_cli_overrides_toml_and_can_demote_performance_errors(tmp_path, capsys) -> None:
    file = tmp_path / "db.py"
    file.write_text(
        "from app.db import UnitOfWork\n"
        "async def lookup(ids: list, rows, uow: UnitOfWork):\n"
        "    for row in rows:\n"
        "        print(row.id in ids)\n"
        "        await uow.session.get(User, row.id)\n",
        encoding="utf-8",
    )
    config = tmp_path / "pyproject.toml"
    config.write_text(
        '[tool.complexity-guard]\ncheck-n-plus-one = true\nfail-on = "warning"\n',
        encoding="utf-8",
    )
    args = ["--config", str(config), "--format=json", str(file)]
    assert run(args + ["--warn-only-performance"]) == 1
    assert [(v["code"], v["severity"]) for v in json.loads(capsys.readouterr().out)] == [
        ("CG005", "warning"), ("CG012", "warning"),
    ]
    assert run(args + ["--warn-only-performance", "--no-check-n-plus-one", "--fail-on=error"]) == 0
    assert [(v["code"], v["severity"]) for v in json.loads(capsys.readouterr().out)] == [("CG005", "warning")]

    file.write_text("for a in x:\n    for b in a:\n        for c in b:\n            pass\n", encoding="utf-8")
    assert run(args + ["--warn-only-performance", "--fail-on=error"]) == 1
    assert [(v["code"], v["severity"]) for v in json.loads(capsys.readouterr().out)] == [("CG001", "error")]



def test_warn_loop_depth_toml_and_cli_thresholds(tmp_path, capsys) -> None:
    file = tmp_path / "nested.py"
    file.write_text("for group in groups:\n    for row in group:\n        use(row)\n", encoding="utf-8")
    config = tmp_path / "pyproject.toml"
    config.write_text("[tool.complexity-guard]\nmax-loop-depth = 2\nwarn-loop-depth = 2\n", encoding="utf-8")
    args = ["--config", str(config), "--format=json", str(file)]

    assert run(args) == 0
    assert [(v["code"], v["severity"], v["loop_line"]) for v in json.loads(capsys.readouterr().out)] == [
        ("CG013", "warning", 1),
    ]
    assert run(args + ["--fail-on=warning"]) == 1
    assert json.loads(capsys.readouterr().out)[0]["code"] == "CG013"
    assert run(args + ["--warn-loop-depth=0"]) == 0
    assert json.loads(capsys.readouterr().out) == []

    assert run(args + ["--max-loop-depth=1", "--warn-only-performance"]) == 1
    assert [(v["code"], v["severity"]) for v in json.loads(capsys.readouterr().out)] == [
        ("CG001", "error"),
    ]



def test_project_mode_links_only_supplied_module_paths_and_formats_call_chain(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    pkg = tmp_path / "demo"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "users.py").write_text(
        "raise RuntimeError('analysis must never import this file')\n"
        "def lookup(items):\n"
        "    for item in items:\n"
        "        use(item)\n",
        encoding="utf-8",
    )
    (pkg / "wrap.py").write_text(
        "from .users import lookup as call_lookup\n"
        "def collect(items):\n"
        "    call_lookup(items)\n",
        encoding="utf-8",
    )
    (pkg / "orders.py").write_text(
        "from demo import wrap as helpers\n"
        "import demo.users\n"
        "def orders(batches):\n"
        "    for batch in batches:\n"
        "        helpers.collect(batch)\n"
        "        demo.users.lookup(batch)\n",
        encoding="utf-8",
    )
    config = tmp_path / "pyproject.toml"
    config.write_text('[tool.complexity-guard]\ncall-loops = "project"\nwarn-loop-depth = 2\n', encoding="utf-8")
    args = ["--config", str(config), "--format=json"]
    assert run(args + ["demo/orders.py"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert run(args + ["--call-loops=file", "demo"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert run(args + ["demo"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [(v["code"], v["line"], v["depth"], v["call_chain"]) for v in data] == [
        ("CG014", 5, 2, ["Loop demo/orders.py:4", "collect()", "lookup()", "Loop demo/users.py:3"]),
        ("CG014", 6, 2, ["Loop demo/orders.py:4", "lookup()", "Loop demo/users.py:3"]),
    ]
    assert run(args + ["--fail-on=warning", "demo"]) == 1



def test_confirmed_call_depth_blocks_with_review_and_warn_only_performance(tmp_path, capsys) -> None:
    file = tmp_path / "source.py"
    file.write_text(
        "async def lookup(rows):\n"
        "    for row in rows:\n"
        "        for cell in row:\n"
        "            use(cell)\n"
        "async def run(groups):\n"
        "    for group in groups:\n"
        "        # complexity-guard: reviewed-call lookup depth=3 - rows contain bounded groups\n"
        "        await lookup(group)\n",
        encoding="utf-8",
    )
    args = ["--call-loops=file", "--warn-only-performance", "--format=json", str(file)]
    assert run(args) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert run(args + ["--block-call-depth"]) == 1
    findings = json.loads(capsys.readouterr().out)
    assert [(v["code"], v["depth"], v["severity"], v["line"]) for v in findings] == [
        ("CG014", 3, "error", 8),
    ]


def test_staged_checks_changed_functions_and_imports_not_old_debt(tmp_path, monkeypatch, capsys) -> None:
    import subprocess

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    monkeypatch.chdir(tmp_path)
    git("init")
    callee = tmp_path / "worker.py"
    callee.write_text(
        "def nested(rows):\n    for row in rows:\n        for cell in row:\n            use(cell)\n"
        "\ndef unrelated():\n    return 0\n",
        encoding="utf-8",
    )
    (tmp_path / "alternate.py").write_text(
        "def nested(rows):\n    for row in rows:\n        for cell in row:\n            use(cell)\n",
        encoding="utf-8",
    )
    caller = tmp_path / "caller.py"
    caller.write_text(
        "from worker import nested as collect\n"
        "def process(groups):\n    for group in groups:\n        collect(group)\n",
        encoding="utf-8",
    )
    git("add", ".")
    git("-c", "user.name=Tests", "-c", "user.email=tests@example.invalid", "commit", "-m", "fixture")
    args = ["--call-loops=staged", "--block-call-depth", "--format=json"]

    original = callee.read_text(encoding="utf-8")
    callee.write_text(original.replace("return 0", "return 1"), encoding="utf-8")
    git("add", "worker.py")
    assert run(args + ["worker.py"]) == 0
    assert json.loads(capsys.readouterr().out) == []

    callee.write_text(original.replace("use(cell)", "use_new(cell)"), encoding="utf-8")
    git("add", "worker.py")
    callee.write_text("def nested(rows):\n    pass\n", encoding="utf-8")
    assert run(args + ["worker.py"]) == 1
    graph = json.loads(capsys.readouterr().out)
    assert [(Path(v["file"]).name, v["code"], v["severity"]) for v in graph] == [
        ("caller.py", "CG014", "error"),
    ]

    caller.write_text(caller.read_text(encoding="utf-8").replace("from worker", "from alternate"), encoding="utf-8")
    git("add", "caller.py")
    assert run(args + ["caller.py"]) == 1
    assert [(v["code"], v["line"]) for v in json.loads(capsys.readouterr().out)] == [("CG014", 4)]

    untracked = tmp_path / "temporary.py"
    untracked.write_text(original + "\nfor group in groups:\n    nested(group)\n", encoding="utf-8")
    assert run(args + [str(untracked)]) == 1
    assert [(v["code"], v["severity"]) for v in json.loads(capsys.readouterr().out)] == [("CG014", "error")]



def test_accepted_call_token_survives_line_moves_and_git_index(tmp_path, monkeypatch, capsys) -> None:
    import subprocess

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    monkeypatch.chdir(tmp_path)
    git("init")
    worker = tmp_path / "worker.py"
    worker.write_text(
        "def lookup(rows):\n"
        "    for row in rows:\n"
        "        for cell in row:\n"
        "            use(cell)\n",
        encoding="utf-8",
    )
    caller = tmp_path / "caller.py"
    caller.write_text(
        "from worker import lookup\n"
        "def handle(batches):\n"
        "    for batch in batches:\n"
        "        lookup(batch)\n",
        encoding="utf-8",
    )
    args = ["--block-call-depth", "--format=json"]
    git("add", ".")
    assert run(args + ["--call-loops=project", "caller.py", "worker.py"]) == 1
    original, = json.loads(capsys.readouterr().out)
    path_token = original["path_token"]
    assert run(args + ["--call-loops=staged", str(caller)]) == 1
    staged, = json.loads(capsys.readouterr().out)
    assert staged["path_token"] == path_token

    worker.write_text("\n\n" + worker.read_text(encoding="utf-8"), encoding="utf-8")
    text = "\n\n" + caller.read_text(encoding="utf-8")
    caller.write_text(text, encoding="utf-8")
    assert run(args + ["--call-loops=project", str(caller), str(worker)]) == 1
    moved, = json.loads(capsys.readouterr().out)
    assert (moved["path_token"], moved["line"]) == (path_token, original["line"] + 2)

    caller.write_text(
        text.replace(
            "        lookup(batch)",
            f"        # complexity-guard: accepted-call lookup depth=3 path={path_token} — входные данные ограничены схемой доставки\n"
            "        lookup(batch)",
        ),
        encoding="utf-8",
    )
    git("add", ".")
    assert run(args + ["--call-loops=project", "caller.py", "worker.py"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert run(args + ["--call-loops=staged", "caller.py"]) == 0
    assert json.loads(capsys.readouterr().out) == []




def test_staged_reports_changed_route_when_an_equal_old_route_was_accepted(tmp_path, monkeypatch, capsys) -> None:
    import subprocess

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    monkeypatch.chdir(tmp_path)
    git("init")
    body = "def lookup(rows):\n    for row in rows:\n        for cell in row:\n            use(cell)\n"
    old = tmp_path / "old_worker.py"
    old.write_text(body, encoding="utf-8")
    new = tmp_path / "new_worker.py"
    new.write_text("def lookup(rows):\n    pass\n", encoding="utf-8")
    caller = tmp_path / "caller.py"
    caller.write_text(
        "from old_worker import lookup as old_lookup\n"
        "from new_worker import lookup as new_lookup\n"
        "def wrap(rows):\n"
        "    old_lookup(rows)\n"
        "    new_lookup(rows)\n"
        "def handle(batches):\n"
        "    for batch in batches:\n"
        "        wrap(batch)\n",
        encoding="utf-8",
    )
    flags = ["--block-call-depth", "--format=json"]
    assert run(flags + ["--call-loops=project", "."]) == 1
    original, = json.loads(capsys.readouterr().out)
    caller.write_text(
        caller.read_text(encoding="utf-8").replace(
            "        wrap(batch)",
            f"        # complexity-guard: accepted-call wrap depth=3 path={original['path_token']} — исходная ветка обрабатывает фиксированный справочник\n"
            "        wrap(batch)",
        ),
        encoding="utf-8",
    )
    git("add", ".")
    git("-c", "user.name=Tests", "-c", "user.email=tests@example.invalid", "commit", "-m", "fixture")
    new.write_text(body, encoding="utf-8")
    git("add", "new_worker.py")

    assert run(flags + ["--call-loops=staged", "new_worker.py"]) == 1
    added, = json.loads(capsys.readouterr().out)
    assert added["depth"] == original["depth"] == 3
    assert added["path_token"] != original["path_token"]
    assert added["call_chain"][-1].endswith("new_worker.py:3")



def test_all_call_paths_set_in_project_and_staged_preserves_new_routes(tmp_path, monkeypatch, capsys) -> None:
    import subprocess

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    def loops(name):
        return f"def {name}(rows):\n    for row in rows:\n        for cell in row:\n            use(cell)\n\n"

    def report(mode, all_paths=False, paths=("caller.py",)):
        extra = ["--all-call-paths"] if all_paths else []
        run(["--block-call-depth", "--format=json", f"--call-loops={mode}", *extra, *paths])
        return [
            row for row in json.loads(capsys.readouterr().out)
            if row["code"] == "CG014" and row["symbol"] == "wrap"
        ]

    monkeypatch.chdir(tmp_path)
    git("init")
    worker = tmp_path / "worker.py"
    source = "".join(loops(name) for name in ("short", "deep", "future"))
    worker.write_text(source, encoding="utf-8")
    caller = tmp_path / "caller.py"
    base = (
        "from worker import deep, future, short\n"
        "def wrap(rows):\n"
        "    short(rows)\n"
        "    for layer in rows:\n"
        "        deep(layer)\n"
        "def handle(batches):\n"
        "    for batch in batches:\n"
        "        wrap(batch)\n"
    )
    caller.write_text(base, encoding="utf-8")
    git("add", ".")
    findings = report("project", all_paths=True, paths=("caller.py", "worker.py"))
    assert [row["depth"] for row in findings] == [4, 3, 3]
    assert len({row["path_token"] for row in findings}) == 3
    assert {row["severity"] for row in findings} == {"error"}
    assert report("project", paths=("caller.py", "worker.py")) == findings[:1]
    staged = report("staged", all_paths=True)
    assert {row["path_token"] for row in staged} == {row["path_token"] for row in findings}

    tested = ",".join(f"{row['depth']}:{row['path_token']}" for row in findings)
    accepted = base.replace(
        "        wrap(batch)",
        f"        # complexity-guard: accepted-call wrap paths={tested} — оба маршрута проверяют фиксированные справочники\n"
        "        wrap(batch)",
    )
    caller.write_text(accepted, encoding="utf-8")
    git("add", "caller.py")
    assert report("project", all_paths=True, paths=("caller.py", "worker.py")) == []
    assert report("staged", all_paths=True) == []
    git("-c", "user.name=Tests", "-c", "user.email=tests@example.invalid", "commit", "-m", "fixture")

    worker.write_text(
        source.replace("\ndef deep", "    for extra in rows:\n        for item in extra:\n            use(item)\n\ndef deep", 1),
        encoding="utf-8",
    )
    git("add", "worker.py")
    new_loop, = report("staged", all_paths=True, paths=("worker.py",))
    assert new_loop["depth"] == 3 and new_loop["path_token"] not in tested

    caller.write_text(accepted.replace("    short(rows)\n", "    short(rows)\n    future(rows)\n"), encoding="utf-8")
    git("add", "caller.py")
    for mode in ("project", "staged"):
        new_routes = report(mode, all_paths=True, paths=("caller.py", "worker.py"))
        assert len(new_routes) == 2
        assert {row["depth"] for row in new_routes} == {3}
        assert any("future()" in row["call_chain"] for row in new_routes)
        assert any(row["path_token"] == new_loop["path_token"] for row in new_routes)
