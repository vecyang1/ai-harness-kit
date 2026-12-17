"""Tests for bootstrap.sh syntax/dry-run and report_html rendering."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from adapters.report_html import render_report_html

KIT_ROOT = Path(__file__).resolve().parent.parent


def test_bootstrap_posix_syntax() -> None:
    proc = subprocess.run(
        ["sh", "-n", str(KIT_ROOT / "bootstrap.sh")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_bootstrap_dry_run_is_non_mutating(tmp_path: Path) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    env = dict(os.environ)
    env["HOME"] = str(fake_home)
    env["HARNESS_HOME"] = str(fake_home)
    env["HARNESS_SKIP_LAUNCHCTL"] = "1"

    proc = subprocess.run(
        [
            "sh",
            str(KIT_ROOT / "bootstrap.sh"),
            "--dry-run",
            "--profile",
            "minimal-cli",
            "--no-schedule",
            "--overlay",
            str(KIT_ROOT / "examples" / "private-overlay-template"),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
    assert "[dry-run]" in proc.stdout
    # Dry-run must not write machine.json or install symlinks in fake_home
    assert not (fake_home / ".config" / "ai-harness" / "machine.json").exists()
    assert not (fake_home / ".local" / "bin" / "harness").exists()


def test_report_html_escapes_and_supports_dark_mode() -> None:
    html_text = render_report_html(
        {
            "run_id": "20261217T033000Z-deadbeef",
            "started_at": "2026-12-17T03:30:00Z",
            "finished_at": "2026-12-17T03:31:00Z",
            "dry_run": False,
            "status": "failed",
            "failed_steps": ["patched_cli"],
            "steps": [
                {
                    "name": "patched_cli",
                    "status": "failed",
                    "exit_code": 1,
                    "duration_ms": 420,
                    "summary": "<script>alert(1)</script>",
                }
            ],
            "doctor": {
                "checks": [
                    {"name": "core_tools", "status": "PASS", "summary": "All tools present"}
                ]
            },
        }
    )
    assert "prefers-color-scheme: dark" in html_text
    assert "<script>alert(1)</script>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text
    assert "Upgrade Failed" in html_text
