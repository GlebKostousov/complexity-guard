"""Contract tests for the optional frontend hook against installed frontend tools."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from complexity_guard import frontend


@pytest.fixture(scope="module")
def frontend_root() -> Path:
    """Use a project with ESLint, TypeScript ESLint and ESLint Plugin Svelte installed."""
    root = os.getenv("COMPLEXITY_GUARD_FRONTEND_ROOT")
    if not root:
        pytest.skip(
            "Set COMPLEXITY_GUARD_FRONTEND_ROOT to run the optional frontend cases"
        )
    return Path(root).resolve()


def run_hook(
    frontend_root: Path, tmp_path: Path, files: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run the same launcher used by pre-commit against temporary source files."""
    paths = []
    for name, content in files.items():
        file = tmp_path / name
        file.write_text(content, encoding="utf-8")
        paths.append(str(file))
    return subprocess.run(
        [
            sys.executable,
            str(frontend.__file__),
            f"--frontend-root={frontend_root}",
            "--api-prefix=@api/",
            "--ignore-api-export=identityKey",
            *paths,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_frontend_skips_node_without_files(monkeypatch, tmp_path: Path) -> None:
    """An empty staged selection works even without Node.js or frontend dependencies."""
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(
        sys, "argv", ["complexity-guard-frontend", f"--frontend-root={tmp_path}"]
    )
    assert frontend.main() == 0


def test_frontend_warns_once_per_http_group(
    frontend_root: Path, tmp_path: Path
) -> None:
    """Check loops, alias/namespace imports, fan-out and bounded or pure expressions."""
    result = run_hook(
        frontend_root,
        tmp_path,
        {
            "requests.ts": """import { save as send, identityKey as key } from '@api/rows';
import * as api from '@api/rows';
for (const row of rows) { await send(row); await fetch(row.url); }
rows.forEach(row => api.get(row.id));
await Promise.all(rows.map(row => fetch(row.url)));
await Promise.allSettled(rows.map(row => row.urgent ? send(row) : api.save(row)));
await Promise.all([fetch('/left'), fetch('/right')]);
await Promise.all([1, 2].map(n => fetch('/' + n)));
await Promise.all(rows.map(row => row.id));
rows.map(row => key(row));
rows.forEach(row => api.identityKey(row));
function local(send) { rows.map(row => send(row)); }
const workers = 4;
for (let offset = 0; offset < rows.length; offset += workers) {
  const batch = rows.slice(offset, offset + workers);
  await Promise.allSettled(batch.map(send));
}
for (let offset = 0; offset < rows.length; offset += 500) {
  const batch = rows.slice(offset, offset + 500);
  await Promise.allSettled(batch.map(send));
}
for (let offset = 0; offset < rows.length; offset += workers) {
  const batch = rows.slice(offset, offset + workers);
  batch.push(...rows);
  await Promise.allSettled(batch.map(send));
}
""",
        },
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    findings = re.findall(r"requests\.ts:(\d+):\d+: (CGF\d+)", result.stdout)
    assert findings == [
        ("3", "CGF001"),
        ("4", "CGF001"),
        ("5", "CGF002"),
        ("6", "CGF002"),
        ("20", "CGF002"),
        ("25", "CGF002"),
    ]


def test_frontend_blocks_only_proven_effects(
    frontend_root: Path, tmp_path: Path
) -> None:
    """Reject the self-triggering effect and leave guarded or unrelated state changes alone."""
    result = run_hook(
        frontend_root,
        tmp_path,
        {
            "Runaway.svelte": """<script lang="ts">
  import { apiGet as load } from '@api/client';
  let n: number = $state(0);
  $effect(() => { void load('/rows'); n++; });
</script>""",
            "runaway.svelte.ts": """let n = $state(0);
$effect(() => { n = n + 1; fetch('/rows'); });""",
            "Safe.svelte": """<script lang="ts">
  import { untrack } from 'svelte';
  import { identityKey } from '@api/rows';
  let n = $state(0);
  let result = $state(0);
  $effect(() => { if (n === 0) { n++; fetch('/rows'); } });
  $effect(() => { untrack(() => n++); fetch('/rows'); });
  $effect(() => { void n; fetch('/rows'); result = 1; });
  $effect(() => { identityKey('/rows'); n++; });
  $effect(() => { fetch('/rows'); let n = 0; n++; });
</script>""",
            "plain.ts": "let n = $state(0); $effect(() => { fetch('/rows'); n++; });",
        },
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    findings = re.findall(r"(\w+\.svelte(?:\.ts)?):(\d+):\d+: (CGF\d+)", result.stdout)
    assert findings == [
        ("Runaway.svelte", "4", "CGF003"),
        ("runaway.svelte.ts", "2", "CGF003"),
    ]
    assert len(result.stdout.splitlines()) == 2, result.stdout
