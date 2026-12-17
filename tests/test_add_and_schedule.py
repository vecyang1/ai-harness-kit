"""Tests for `harness add` and `harness schedule` subcommands."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import plistlib
from pathlib import Path

from adapters.toml_compat import load_file

KIT_ROOT = Path(__file__).resolve().parent.parent


def _load_harness_module():
    loader = importlib.machinery.SourceFileLoader("harness_cli", str(KIT_ROOT / "bin" / "harness"))
    spec = importlib.util.spec_from_loader("harness_cli", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_harness_add_all_types_and_idempotency(tmp_path: Path) -> None:
    mod = _load_harness_module()
    overlay = tmp_path / "overlay"
    parser = mod.build_parser()

    cases = [
        ["add", "ripgrep", "--type", "brew", "--overlay", str(overlay)],
        ["add", "uv", "--type", "mise", "--version", "latest", "--overlay", str(overlay)],
        [
            "add",
            "cockpit-tools",
            "--type",
            "gh-dmg",
            "--repo",
            "example/cockpit",
            "--asset",
            "arm64\\.dmg$",
            "--app",
            "Cockpit.app",
            "--overlay",
            str(overlay),
        ],
        [
            "add",
            "custom-agent",
            "--type",
            "patched",
            "--cmd",
            "echo up",
            "--check",
            "echo ok",
            "--rollback",
            "echo rb",
            "--overlay",
            str(overlay),
        ],
        [
            "add",
            "my-script",
            "--type",
            "custom",
            "--check",
            "echo healthy",
            "--overlay",
            str(overlay),
        ],
    ]

    for argv in cases:
        rc, res = mod.run_add(parser.parse_args(argv))
        assert rc == 0
        assert res["status"] == "added"
        # Second invocation must be idempotent
        rc2, res2 = mod.run_add(parser.parse_args(argv))
        assert rc2 == 0
        assert res2["status"] == "already_exists"

    assert len(load_file(overlay / "manifests" / "brew.toml")["formulae"]) == 1
    assert len(load_file(overlay / "manifests" / "mise.toml")["tools"]) == 1
    assert len(load_file(overlay / "manifests" / "gh_dmg.toml")["apps"]) == 1
    assert len(load_file(overlay / "manifests" / "adapters.toml")["patched_cli"]) == 2


def test_schedule_install_status_uninstall_macos_zero_documents(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    home = tmp_path / "home"
    state = home / ".local" / "state" / "ai-harness"
    agents = home / "Library" / "LaunchAgents"
    installed_bin = home / ".local" / "bin" / "harness"
    installed_bin.parent.mkdir(parents=True)
    installed_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    installed_bin.chmod(0o755)

    monkeypatch.setenv("HARNESS_HOME", str(home))
    monkeypatch.setenv("HARNESS_STATE_DIR", str(state))
    monkeypatch.setenv("HARNESS_LAUNCHAGENTS_DIR", str(agents))
    monkeypatch.setenv("HARNESS_SKIP_LAUNCHCTL", "1")
    monkeypatch.setattr(mod.platform, "system", lambda: "Darwin")

    rc0, st0 = mod.run_schedule("status")
    assert rc0 == 0 and st0["status"] == "not_installed"

    rc1, st1 = mod.run_schedule("install")
    assert rc1 == 0 and st1["status"] == "installed"
    plist_path = agents / "com.ai-harness.daily.plist"
    assert plist_path.is_file()

    raw_text = plist_path.read_text(encoding="utf-8")
    assert "/Documents/" not in raw_text

    parsed = plistlib.loads(raw_text.encode("utf-8"))
    assert parsed["Label"] == "com.ai-harness.daily"
    assert parsed["RunAtLoad"] is False
    assert parsed["StartCalendarInterval"] == {"Hour": 3, "Minute": 30}

    rc2, st2 = mod.run_schedule("uninstall")
    assert rc2 == 0 and st2["status"] == "uninstalled"
    assert not plist_path.exists()

    # Guard: installing with a /Documents/ state path must be refused
    monkeypatch.setenv("HARNESS_STATE_DIR", str(home / "Documents" / "bad-state"))
    rc_bad, st_bad = mod.run_schedule("install")
    assert rc_bad == 1
    assert st_bad["status"] == "failed"
    assert "/Documents/" in st_bad["reason"]
