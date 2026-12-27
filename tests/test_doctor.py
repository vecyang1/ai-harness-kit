"""Tests for `harness doctor` health checks and three-state verdict contract."""

from __future__ import annotations

import datetime as dt
import importlib.machinery
import importlib.util
import json
import os
import plistlib
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parent.parent


def _load_harness_module():
    loader = importlib.machinery.SourceFileLoader("harness_cli", str(KIT_ROOT / "bin" / "harness"))
    spec = importlib.util.spec_from_loader("harness_cli", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_git_rebase_locks_detection(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    fake_brew = tmp_path / "homebrew"
    (fake_brew / ".git").mkdir(parents=True)
    monkeypatch.setenv("HARNESS_HOMEBREW_PREFIX", str(fake_brew))

    clean = mod._check_git_rebase_locks("darwin")
    assert clean["status"] == "PASS"

    (fake_brew / ".git" / "rebase-merge").mkdir()
    stuck = mod._check_git_rebase_locks("darwin")
    assert stuck["status"] == "FAIL"
    assert len(stuck["locks"]) == 1

    # Linux ignores Homebrew macOS lock check
    assert mod._check_git_rebase_locks("linux")["status"] == "PASS"


def test_path_shadow_detects_stale_opencode(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    fake_home = tmp_path / "home"
    stale_dir = fake_home / ".opencode" / "bin"
    stale_dir.mkdir(parents=True)
    stale_bin = stale_dir / "opencode"
    stale_bin.write_text("#!/bin/sh\necho 1.0\n", encoding="utf-8")
    stale_bin.chmod(0o755)

    brew_dir = tmp_path / "brew" / "bin"
    brew_dir.mkdir(parents=True)
    brew_bin = brew_dir / "opencode"
    brew_bin.write_text("#!/bin/sh\necho 2.0\n", encoding="utf-8")
    brew_bin.chmod(0o755)

    # Simulate _find_all_in_path returning stale ~/.opencode/bin before /opt/homebrew/bin
    monkeypatch.setattr(
        mod,
        "_find_all_in_path",
        lambda binary, _path: (
            [str(stale_bin), "/opt/homebrew/bin/opencode"] if binary == "opencode" else []
        ),
    )
    res = mod._check_path_shadow(fake_home)
    assert res["status"] == "FAIL"
    assert res["shadows"][0]["binary"] == "opencode"


def test_launchd_health_flags_wild_updater_and_documents_ref(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    agents_dir = tmp_path / "LaunchAgents"
    agents_dir.mkdir()
    overlay_dir = tmp_path / "overlay"
    (overlay_dir / "manifests").mkdir(parents=True)
    (overlay_dir / "manifests" / "hooks-whitelist.toml").write_text(
        '[launchd]\nallowed_labels = ["com.ai-harness.daily"]\nallowed_prefixes = ["com.apple."]\n',
        encoding="utf-8",
    )

    monkeypatch.setenv("HARNESS_LAUNCHAGENTS_DIR", str(agents_dir))
    monkeypatch.setenv("HARNESS_SKIP_LAUNCHCTL", "1")

    # Clean allowed plist
    good_plist = {
        "Label": "com.ai-harness.daily",
        "ProgramArguments": ["/usr/local/bin/harness", "upgrade"],
        "StandardOutPath": str(tmp_path / "state" / "out.log"),
    }
    with (agents_dir / "com.ai-harness.daily.plist").open("wb") as handle:
        plistlib.dump(good_plist, handle)

    assert mod._check_launchd_health("darwin", tmp_path, overlay_dir)["status"] == "PASS"

    # Wild updater plist + /Documents/ path
    bad_plist = {
        "Label": "com.rogue.tool-updater",
        "ProgramArguments": ["/bin/sh", str(tmp_path / "Documents" / "run.sh")],
    }
    with (agents_dir / "com.rogue.tool-updater.plist").open("wb") as handle:
        plistlib.dump(bad_plist, handle)

    bad = mod._check_launchd_health("darwin", tmp_path, overlay_dir)
    assert bad["status"] == "FAIL"
    assert "com.rogue.tool-updater.plist" in bad["wild_updaters"]
    assert "com.rogue.tool-updater.plist" in bad["documents_plists"]


def test_launchd_health_allows_explicit_documents_label(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    agents_dir = tmp_path / "LaunchAgents"
    agents_dir.mkdir()
    overlay_dir = tmp_path / "overlay"
    (overlay_dir / "manifests").mkdir(parents=True)
    (overlay_dir / "manifests" / "hooks-whitelist.toml").write_text(
        '[launchd]\n'
        'allowed_labels = ["com.ai-harness.daily", "com.vec.n8n-operations-hub"]\n'
        'ignored_documents_labels = ["com.vec.n8n-operations-hub"]\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("HARNESS_LAUNCHAGENTS_DIR", str(agents_dir))
    monkeypatch.setenv("HARNESS_SKIP_LAUNCHCTL", "1")

    n8n_plist = {
        "Label": "com.vec.n8n-operations-hub",
        "ProgramArguments": [
            "/opt/homebrew/bin/node",
            str(tmp_path / "Documents" / "26.09.07-n8n-operations-hub" / "app.js"),
        ],
    }
    with (agents_dir / "com.vec.n8n-operations-hub.plist").open("wb") as handle:
        plistlib.dump(n8n_plist, handle)

    result = mod._check_launchd_health("darwin", tmp_path, overlay_dir)
    assert result["status"] == "PASS"
    assert result["documents_plists"] == []


def test_external_receipts_fresh_stale_and_failed(tmp_path: Path) -> None:
    mod = _load_harness_module()
    receipts = tmp_path / "receipts"
    receipts.mkdir()

    now = dt.datetime.now(dt.timezone.utc)
    fresh_ts = (now - dt.timedelta(hours=2)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    stale_ts = (now - dt.timedelta(hours=40)).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    (receipts / "backup-ok.json").write_text(
        json.dumps({"lane": "backup-ok", "finished_at": fresh_ts, "exit_code": 0, "max_age_hours": 36}),
        encoding="utf-8",
    )
    assert mod._check_external_receipts(receipts, strict=False)["status"] == "PASS"

    (receipts / "backup-stale.json").write_text(
        json.dumps({"lane": "backup-stale", "finished_at": stale_ts, "exit_code": 0, "max_age_hours": 36}),
        encoding="utf-8",
    )
    assert mod._check_external_receipts(receipts, strict=False)["status"] == "WARN"
    assert mod._check_external_receipts(receipts, strict=True)["status"] == "FAIL"

    (receipts / "backup-fail.json").write_text(
        json.dumps({"lane": "backup-fail", "finished_at": fresh_ts, "exit_code": 2, "summary": "network error"}),
        encoding="utf-8",
    )
    assert mod._check_external_receipts(receipts, strict=False)["status"] == "FAIL"
