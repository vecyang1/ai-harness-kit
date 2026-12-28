"""Declarative upgrade + patch replay + contract check + rollback runner."""

from __future__ import annotations

import platform
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from adapters.toml_compat import load_file


def _default_cmd_runner(cmd: str, timeout: int) -> tuple[int, str]:
    try:
        argv = shlex.split(cmd)
        if not argv:
            return 2, "Command is empty"
        proc = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        if len(out) > 1200:
            out = out[-1200:]
        return proc.returncode, out
    except ValueError as exc:
        return 2, f"Invalid command: {exc}"
    except subprocess.TimeoutExpired:
        return 124, f"Command timed out after {timeout}s"
    except OSError as exc:
        return 127, f"Command failed: {exc}"


def run_patched_clis(
    manifest_path: Path,
    *,
    dry_run: bool = False,
    current_platform: str | None = None,
    cmd_runner: Callable[[str, int], tuple[int, str]] | None = None,
) -> dict[str, Any]:
    """Run declarative patched/custom CLI entries from manifests/adapters.toml.

    Contract:
    - Runs upgrade_cmd, then optional patch_cmd, then optional check_cmd.
    - If patch_cmd or check_cmd fails and rollback_cmd is declared, runs
      rollback_cmd, records rolled_back=True, and still marks the entry failed
      (anti-fake-green invariant).
    """
    if not manifest_path.is_file():
        return {"status": "skipped", "reason": f"Manifest not found: {manifest_path}", "items": []}

    data = load_file(manifest_path)
    entries = data.get("patched_cli", [])
    if not entries:
        return {"status": "skipped", "reason": "No [[patched_cli]] entries declared", "items": []}

    plat = (current_platform or platform.system()).lower()
    runner = cmd_runner or _default_cmd_runner

    items: list[dict[str, Any]] = []
    any_failed = False

    for entry in entries:
        name = str(entry.get("name", "")).strip()
        if not name or entry.get("enabled", True) is False:
            continue

        platforms = entry.get("platforms")
        if isinstance(platforms, list) and platforms:
            allowed = {str(p).lower() for p in platforms}
            if plat not in allowed:
                items.append(
                    {
                        "name": name,
                        "status": "skipped",
                        "reason": f"platform {plat} not in {sorted(allowed)}",
                    }
                )
                continue

        upgrade_cmd = str(entry.get("upgrade_cmd", "")).strip()
        patch_cmd = str(entry.get("patch_cmd", "")).strip()
        check_cmd = str(entry.get("check_cmd", "")).strip()
        rollback_cmd = str(entry.get("rollback_cmd", "")).strip()
        timeout = int(entry.get("timeout_seconds", 300))

        if not upgrade_cmd and not check_cmd:
            any_failed = True
            items.append(
                {
                    "name": name,
                    "status": "failed",
                    "reason": "Neither upgrade_cmd nor check_cmd configured",
                }
            )
            continue

        if dry_run:
            items.append(
                {
                    "name": name,
                    "status": "dry_run",
                    "upgrade_cmd": upgrade_cmd,
                    "patch_cmd": patch_cmd,
                    "check_cmd": check_cmd,
                    "has_rollback": bool(rollback_cmd),
                }
            )
            continue

        started = time.monotonic()
        rolled_back = False
        rollback_rc: int | None = None
        failure_stage: str | None = None
        last_output = ""
        rc = 0

        if upgrade_cmd:
            rc, last_output = runner(upgrade_cmd, timeout)
            if rc != 0:
                failure_stage = "upgrade"

        if failure_stage is None and patch_cmd:
            rc, last_output = runner(patch_cmd, timeout)
            if rc != 0:
                failure_stage = "patch"

        if failure_stage is None and check_cmd:
            rc, last_output = runner(check_cmd, timeout)
            if rc != 0:
                failure_stage = "check"

        if failure_stage in {"patch", "check"} and rollback_cmd:
            rb_rc, rb_out = runner(rollback_cmd, timeout)
            rolled_back = True
            rollback_rc = rb_rc
            if rb_out:
                last_output = f"{last_output}\n[rollback rc={rb_rc}] {rb_out}".strip()

        duration_ms = int((time.monotonic() - started) * 1000)
        if failure_stage is not None:
            any_failed = True
            items.append(
                {
                    "name": name,
                    "status": "failed",
                    "failed_stage": failure_stage,
                    "exit_code": rc,
                    "rolled_back": rolled_back,
                    "rollback_exit_code": rollback_rc,
                    "duration_ms": duration_ms,
                    "output": last_output,
                }
            )
        else:
            items.append(
                {
                    "name": name,
                    "status": "ok",
                    "exit_code": 0,
                    "rolled_back": False,
                    "duration_ms": duration_ms,
                    "output": last_output,
                }
            )

    return {
        "status": "failed" if any_failed else "ok",
        "dry_run": dry_run,
        "items": items,
    }
