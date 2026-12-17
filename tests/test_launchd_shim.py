"""Tests for TCC-safe launchd_shim runner and automatic receipt emission."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from adapters.launchd_shim import run_job_spec


def test_run_job_spec_success_emits_receipt(tmp_path: Path) -> None:
    specs_dir = tmp_path / "specs"
    receipts_dir = tmp_path / "receipts"
    work_dir = tmp_path / "work"
    specs_dir.mkdir()
    work_dir.mkdir()

    spec = {
        "label": "com.example.backup",
        "argv": [sys.executable, "-c", "import os; open('touched.txt','w').write(os.getcwd())"],
        "working_directory": str(work_dir),
        "keepalive": False,
        "record_receipt": True,
        "max_age_hours": 24,
    }
    (specs_dir / "com.example.backup.json").write_text(json.dumps(spec), encoding="utf-8")

    rc = run_job_spec("com.example.backup", specs_dir=specs_dir, receipts_dir=receipts_dir)
    assert rc == 0
    assert (work_dir / "touched.txt").is_file()

    receipt_path = receipts_dir / "com.example.backup.json"
    assert receipt_path.is_file()
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert receipt["lane"] == "com.example.backup"
    assert receipt["exit_code"] == 0
    assert receipt["max_age_hours"] == 24.0


def test_run_job_spec_failure_records_nonzero_receipt(tmp_path: Path) -> None:
    specs_dir = tmp_path / "specs"
    receipts_dir = tmp_path / "receipts"
    specs_dir.mkdir()

    spec = {
        "label": "com.example.failing",
        "argv": [sys.executable, "-c", "raise SystemExit(3)"],
        "keepalive": False,
        "record_receipt": True,
    }
    (specs_dir / "com.example.failing.json").write_text(json.dumps(spec), encoding="utf-8")

    rc = run_job_spec("com.example.failing", specs_dir=specs_dir, receipts_dir=receipts_dir)
    assert rc == 3
    receipt = json.loads((receipts_dir / "com.example.failing.json").read_text(encoding="utf-8"))
    assert receipt["exit_code"] == 3
    assert "exited 3" in receipt["summary"]


def test_run_job_spec_missing_returns_2(tmp_path: Path) -> None:
    rc = run_job_spec("com.example.missing", specs_dir=tmp_path, receipts_dir=tmp_path)
    assert rc == 2


def test_run_job_spec_preserves_empty_string_arg(tmp_path: Path) -> None:
    specs_dir = tmp_path / "specs"
    receipts_dir = tmp_path / "receipts"
    specs_dir.mkdir()
    out_file = tmp_path / "args.json"
    spec = {
        "label": "com.example.emptyarg",
        "argv": [
            sys.executable,
            "-c",
            "import json, sys; open(sys.argv[1], 'w').write(json.dumps(sys.argv[2:]))",
            str(out_file),
            "--email",
            "",
            "--flag",
        ],
        "keepalive": False,
        "record_receipt": True,
    }
    (specs_dir / "com.example.emptyarg.json").write_text(json.dumps(spec), encoding="utf-8")

    rc = run_job_spec("com.example.emptyarg", specs_dir=specs_dir, receipts_dir=receipts_dir)
    assert rc == 0
    assert json.loads(out_file.read_text(encoding="utf-8")) == ["--email", "", "--flag"]
