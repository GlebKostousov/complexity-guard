"""Ограниченный анализ файлов из индекса Git для запуска при коммите."""

from collections import deque
from dataclasses import replace
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Callable

from ._call_analysis import Module, graph_violations
from ._call_paths import Changes
from ._call_index import Imported, Name
from ._diagnostics import Violation
from .checker import _inspect, check_files
from .config import Config

_IMPORT_LEVELS = 6
_FILE_LIMIT = 180
_REVERSE_LIMIT = 45
_DIFF_HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false", *args],
        cwd=root, capture_output=True, check=False,
    )


class IndexFiles:
    """Сопоставить имена модулей с отслеживаемыми файлами и объектами Git."""

    def __init__(self, data: bytes, excluded: Callable[[Path], bool]) -> None:
        self.blobs: dict[str, bytes] = {}
        for record in data.split(b"\0"):
            if not record:
                continue
            metadata, name = record.split(b"\t", 1)
            mode, blob, stage = metadata.split()
            if stage != b"0" or mode not in {b"100644", b"100755"}:
                continue
            path = os.fsdecode(name)
            if path.endswith(".py") and not excluded(Path(path)):
                self.blobs[path] = blob
        self.names: dict[Name, str | None] = {}
        self.packages: dict[str, Name] = {}
        for name in self.blobs:
            parts = PurePosixPath(name).with_suffix("").parts
            if len(parts) > 1 and parts[0] == "src" and "src/__init__.py" not in self.blobs:
                parts = parts[1:]
            package = parts[-1] == "__init__"
            if package:
                parts = parts[:-1]
            self.packages[name] = parts if package else parts[:-1]
            if parts:
                self.names[parts] = None if parts in self.names else name

    def dependencies(self, name: str, refs: list[Imported]) -> set[str]:
        package = self.packages.get(name)
        if package is None:
            return set()
        result = set()
        for ref in refs:
            if ref.level > len(package):
                continue
            prefix = package[:len(package) + 1 - ref.level] if ref.level else ()
            path = (*prefix, *ref.path)
            for size in range(1, len(path) + 1):
                if target := self.names.get(path[:size]):
                    result.add(target)
        for size in range(1, len(package) + 1):
            if target := self.names.get(package[:size]):
                result.add(target)
        result.discard(name)
        return result


class BlobReader:
    """Читать только известные объекты через один batched-процесс Git."""

    def __init__(self, root: Path) -> None:
        self.process = subprocess.Popen(
            ["git", "cat-file", "--batch"], cwd=root,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )

    def read(self, blob: bytes) -> str:
        stdin, stdout = self.process.stdin, self.process.stdout
        stdin.write(blob + b"\n")
        stdin.flush()
        header = stdout.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError(f"Git object is not a blob: {blob.decode('ascii')}")
        size = int(header[2])
        data = stdout.read(size)
        stdout.read(1)
        if len(data) != size:
            raise OSError("Git returned an incomplete blob")
        return data.decode("utf-8")

    def __enter__(self) -> "BlobReader":
        return self

    def __exit__(self, *_) -> None:
        self.process.stdin.close()
        self.process.stdout.close()
        self.process.wait()


def changes_in(root: Path, files: list[str]) -> dict[str, list[tuple[int, int]]]:
    if not files:
        return {}
    result = git(root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames", "--unified=0", "--", *files)
    if result.returncode:
        raise OSError("git diff --cached failed")
    changes: dict[str, list[tuple[int, int]]] = {}
    lines = None
    for line in result.stdout.splitlines():
        if line.startswith(b"+++ b/"):
            lines = changes.setdefault(os.fsdecode(line[6:]), [])
        elif line.startswith(b"+++ "):
            lines = None
        elif lines is not None and (match := _DIFF_HUNK.match(line)):
            first = max(1, int(match[1]))
            count = int(match[2]) if match[2] else 1
            lines.append((first, first + max(0, count - 1)))
    return changes


def reverse_importers(root: Path, seeds: set[str], index: IndexFiles) -> tuple[list[str], bool]:
    leaves = {
        path[-1] for path, target in index.names.items()
        if target in seeds and path[-1].isidentifier()
    }
    if not leaves:
        return [], False
    if len(leaves) > 60:
        return [], True
    names = "|".join(sorted(leaves))
    # Search candidates broadly, but resolve their imports in the AST before using them.
    pattern = rf"(^[[:space:]]*(from|import)[[:space:]]+.*|^[[:space:]]*)[^[:alnum:]_]*({names})([^[:alnum:]_]|$)"
    result = git(root, "grep", "--cached", "-l", "-z", "-E", "-e", pattern, "--", "*.py")
    if result.returncode not in {0, 1}:
        return [], True
    candidates = sorted({
        os.fsdecode(path) for path in result.stdout.split(b"\0") if os.fsdecode(path) in index.blobs
    } - seeds)
    return candidates[:_REVERSE_LIMIT], len(candidates) > _REVERSE_LIMIT


def report_limit(config: Config, fallback: bool = False) -> None:
    if fallback:
        msg = {
            "ru": "Не удалось прочитать индекс Git. Включён анализ отдельных переданных файлов.",
            "en": "Could not read the Git index. Checking only supplied files independently.",
        }
    else:
        msg = {
            "ru": "Анализ индекса Git неполон. Проверьте проект с --call-loops=project.",
            "en": "Git index analysis is incomplete. Run --call-loops=project for a wider check.",
        }
    print(msg.get(config.lang, msg["en"]), file=sys.stderr)


def check_staged(
    files: list[Path], config: Config, excluded: Callable[[Path], bool], *, auto: bool = False,
) -> list[tuple[Path, Violation]]:
    try:
        info = git(Path.cwd(), "rev-parse", "--show-toplevel")
        if info.returncode:
            raise OSError("No Git index")
        root = Path(os.fsdecode(info.stdout.strip()))
        records = git(root, "ls-files", "--stage", "-z", "--", "*.py")
        if records.returncode:
            raise OSError("Cannot list index files")
        index = IndexFiles(records.stdout, excluded)
        if auto:
            paths = git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z", "--", "*.py")
            if paths.returncode:
                raise OSError("Cannot find staged files")
            files = [root / os.fsdecode(path) for path in paths.stdout.split(b"\0") if os.fsdecode(path) in index.blobs]
        return inspect_staged(root, files, index, config)
    except OSError:
        report_limit(config, fallback=True)
        return check_files(files, replace(config, call_loops="file"))


def inspect_staged(
    root: Path, files: list[Path], index: IndexFiles, config: Config,
) -> list[tuple[Path, Violation]]:
    tracked = {}
    fallback = []
    for file in files:
        path = file.resolve()
        key = path.relative_to(root).as_posix() if path.is_relative_to(root) else ""
        if key in index.blobs:
            tracked[key] = file
        else:
            fallback.append(file)
    result = check_files(fallback, replace(config, call_loops="file")) if fallback else []
    if not tracked:
        return result
    tracked_keys = list(tracked)
    changes = {}
    for start in range(0, len(tracked_keys), 100):
        changes.update(changes_in(root, tracked_keys[start:start + 100]))
    allowed: Changes = {tracked[key]: ranges for key, ranges in changes.items()}
    reverse, limited = reverse_importers(root, set(changes), index) if allowed else ([], False)
    queue = deque([(key, 0) for key in tracked] + [(key, 0) for key in reverse])
    seen = set()
    modules: list[Module] = []
    with BlobReader(root) as reader:
        while queue and len(seen) < _FILE_LIMIT:
            key, depth = queue.popleft()
            if key in seen:
                continue
            seen.add(key)
            path = tracked.get(key, root / key)
            try:
                source = reader.read(index.blobs[key])
            except (OSError, UnicodeDecodeError, ValueError):
                limited = True
                continue
            violations, module = _inspect(source, config, path)
            if key in tracked:
                result.extend((path, value) for value in violations)
            if module is None or not allowed:
                continue
            dependencies = index.dependencies(key, module.index.imports)
            if key in reverse and key not in tracked and not dependencies.intersection(tracked):
                continue
            modules.append(module)
            if depth >= _IMPORT_LEVELS:
                limited |= bool(dependencies - seen)
            else:
                queue.extend((dependency, depth + 1) for dependency in sorted(dependencies - seen))
    if limited or any(key not in seen for key, _ in queue):
        report_limit(config)
    if modules:
        result.extend(graph_violations(modules, config, allowed))
    return sorted(result, key=lambda match: (str(match[0]), match[1].line, match[1].column, match[1].code))
