"""TCC-safe launchd job runner and external backup receipt emitter.

Keeps ~/Library/LaunchAgents/*.plist completely free of /Documents/ paths while
preserving original WorkingDirectory/ProgramArguments in ~/.local/state/ai-harness/launchd-specs/
and recording standardized health receipts to ~/.local/state/ai-harness/receipts/.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def write_receipt(
    receipts_dir: Path,
    *,
    lane: str,
    exit_code: int,
    duration_ms: int,
    summary: str,
    max_age_hours: float = 36,
) -> Path:
    receipts_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "lane": lane,
        "finished_at": _utc_now(),
        "exit_code": int(exit_code),
        "duration_ms": int(duration_ms),
        "max_age_hours": float(max_age_hours),
        "summary": summary[:400],
    }
    target = receipts_dir / f"{lane}.json"
    tmp = receipts_dir / f".{lane}.{os.getpid()}.json.tmp"
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


def run_job_spec(
    label: str,
    *,
    specs_dir: Path,
    receipts_dir: Path,
    exec_keepalive: bool = True,
) -> int:
    spec_path = specs_dir / f"{label}.json"
    if not spec_path.is_file():
        sys.stderr.write(f"[harness run-job] Missing spec: {spec_path}\n")
        return 2

    try:
        spec: dict[str, Any] = json.loads(spec_path.read_text(encoding="utf-8"))
    except Exception as exc:
        sys.stderr.write(f"[harness run-job] Invalid spec JSON {spec_path}: {exc}\n")
        return 2

    argv = [str(x) for x in (spec.get("argv") or []) if x is not None]
    if not argv:
        sys.stderr.write(f"[harness run-job] Empty argv in {spec_path}\n")
        return 2

    workdir = str(spec.get("working_directory") or "").strip()
    env = dict(os.environ)
    extra_env = spec.get("env")
    if isinstance(extra_env, dict):
        for k, v in extra_env.items():
            env[str(k)] = str(v)

    keepalive = bool(spec.get("keepalive", False))
    record_receipt = bool(spec.get("record_receipt", not keepalive))
    max_age_hours = float(spec.get("max_age_hours", 36))

    if keepalive and exec_keepalive:
        if workdir and os.path.isdir(workdir):
            os.chdir(workdir)
        os.execve(argv[0], argv, env)

    t0 = time.monotonic()
    cwd = workdir if (workdir and os.path.isdir(workdir)) else None
    try:
        proc = subprocess.run(argv, cwd=cwd, env=env, check=False)
        rc = proc.returncode
        summary = "ok" if rc == 0 else f"exited {rc}"
    except Exception as exc:
        rc = 127
        summary = f"spawn error: {exc}"
        sys.stderr.write(f"[harness run-job] {label}: {summary}\n")

    dur_ms = int((time.monotonic() - t0) * 1000)
    if record_receipt:
        write_receipt(
            receipts_dir,
            lane=label,
            exit_code=rc,
            duration_ms=dur_ms,
            summary=summary,
            max_age_hours=max_age_hours,
        )
    return rc
