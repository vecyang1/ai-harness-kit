"""Tests for `harness upgrade`, topgrade safety merge, locking, and anti-fake-green."""

from __future__ import annotations

import fcntl
import http.server
import importlib.machinery
import importlib.util
import json
import threading
from pathlib import Path
from typing import Any

import pytest

KIT_ROOT = Path(__file__).resolve().parent.parent


def _load_harness_module():
    loader = importlib.machinery.SourceFileLoader("harness_cli", str(KIT_ROOT / "bin" / "harness"))
    spec = importlib.util.spec_from_loader("harness_cli", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _setup_clean_sandbox(tmp_path: Path, monkeypatch) -> dict[str, Path]:
    home = tmp_path / "home"
    state = home / ".local" / "state" / "ai-harness"
    config = home / ".config" / "ai-harness"
    overlay = tmp_path / "overlay"
    agents = home / "Library" / "LaunchAgents"
    skills = home / ".agents" / "skills"
    brew = tmp_path / "brew"
    for d in (home, state, config, overlay / "manifests", agents, skills, brew / ".git"):
        d.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("HARNESS_HOME", str(home))
    monkeypatch.setenv("HARNESS_STATE_DIR", str(state))
    monkeypatch.setenv("HARNESS_CONFIG_DIR", str(config))
    monkeypatch.setenv("HARNESS_OVERLAY_DIR", str(overlay))
    monkeypatch.setenv("HARNESS_LAUNCHAGENTS_DIR", str(agents))
    monkeypatch.setenv("HARNESS_SKILLS_DIRS", str(skills))
    monkeypatch.setenv("HARNESS_HOMEBREW_PREFIX", str(brew))
    monkeypatch.setenv("HARNESS_SKIP_LAUNCHCTL", "1")
    monkeypatch.setenv("HARNESS_PROFILE", "minimal-cli")
    return {"home": home, "state": state, "overlay": overlay, "brew": brew}


def test_merge_topgrade_enforces_mandatory_disables(tmp_path: Path) -> None:
    mod = _load_harness_module()
    base = KIT_ROOT / "configs" / "topgrade.base.toml"
    overlay_tg = tmp_path / "topgrade.overlay.toml"
    # Even if an overlay attempts to empty misc.disable, mandatory entries stay disabled.
    overlay_tg.write_text('[misc]\ndisable = []\ncleanup = true\n', encoding="utf-8")

    merged = mod.merge_topgrade_config(base, overlay_tg)
    disabled = set(merged["misc"]["disable"])
    assert {"skills", "antigravity_cli", "claude_code"}.issubset(disabled)
    assert merged["misc"]["cleanup"] is True


def test_merge_topgrade_preserves_base_disables_and_layers_profile_overlay(tmp_path: Path) -> None:
    mod = _load_harness_module()
    base = KIT_ROOT / "configs" / "topgrade.base.toml"
    overlay_tg = tmp_path / "topgrade.overlay.toml"
    profile_tg = tmp_path / "topgrade.linux-vps.toml"
    overlay_tg.write_text('[misc]\ndisable = ["snap"]\n', encoding="utf-8")
    profile_tg.write_text('[misc]\ndisable = ["node", "firmware", "certbot", "snap"]\n', encoding="utf-8")

    merged = mod.merge_topgrade_config(base, overlay_tg, extra_paths=[profile_tg])
    disabled_list = merged["misc"]["disable"]
    assert len(disabled_list) == len(set(disabled_list))
    assert {
        "skills",
        "antigravity_cli",
        "claude_code",
        "containers",
        "self_update",
        "system",
        "snap",
        "node",
        "firmware",
        "certbot",
    }.issubset(set(disabled_list))


def test_merge_topgrade_mac_primary_disables_brew_cask_without_losing_base_or_formula(
    tmp_path: Path,
) -> None:
    mod = _load_harness_module()
    base = KIT_ROOT / "configs" / "topgrade.base.toml"
    profile_tg = tmp_path / "topgrade.mac-primary.toml"
    profile_tg.write_text(
        '[misc]\ndisable = ["brew_cask", "skills"]\n',
        encoding="utf-8",
    )

    merged = mod.merge_topgrade_config(base, None, extra_paths=[profile_tg])
    disabled_list = merged["misc"]["disable"]
    assert len(disabled_list) == len(set(disabled_list))
    assert "brew_cask" in disabled_list
    assert "brew_formula" not in disabled_list
    assert {
        "skills",
        "antigravity_cli",
        "claude_code",
        "containers",
        "self_update",
        "system",
    }.issubset(set(disabled_list))


def _run_topgrade_env_capture(
    tmp_path: Path,
    monkeypatch,
    *,
    system_name: str,
    overlay_toml: str | None = None,
    preset_env: str | None = None,
    merged_override: dict[str, Any] | None = None,
    stub_dump_toml: bool = False,
) -> tuple[int, dict, dict]:
    mod = _load_harness_module()
    sb = _setup_clean_sandbox(tmp_path, monkeypatch)
    monkeypatch.setenv("HARNESS_KIT_DIR", str(KIT_ROOT))
    monkeypatch.setattr(mod.platform, "system", lambda: system_name)
    monkeypatch.setattr(
        mod,
        "_check_core_tools",
        lambda _plat, _prof, *, strict: {"name": "core_tools", "status": "PASS", "summary": "ok"},
    )
    monkeypatch.setattr(
        mod,
        "_check_path_shadow",
        lambda _home: {"name": "path_shadow", "status": "PASS", "summary": "ok"},
    )
    monkeypatch.delenv("HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS", raising=False)
    if preset_env is not None:
        monkeypatch.setenv("HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS", preset_env)

    if overlay_toml is not None:
        overlay_cfg_dir = sb["overlay"] / "configs"
        overlay_cfg_dir.mkdir(parents=True, exist_ok=True)
        (overlay_cfg_dir / "topgrade.overlay.toml").write_text(overlay_toml, encoding="utf-8")

    if merged_override is not None:
        monkeypatch.setattr(mod, "merge_topgrade_config", lambda *_args, **_kwargs: merged_override)
    if stub_dump_toml:
        monkeypatch.setattr(mod, "dump_toml", lambda _cfg: "[misc]\n")

    capture_file = tmp_path / "captured_env.json"
    stub_bin = tmp_path / "bin"
    stub_bin.mkdir()
    stub_tg = stub_bin / "topgrade"
    stub_tg.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, pathlib\n"
        f"pathlib.Path({str(capture_file)!r}).write_text(\n"
        "    json.dumps({\n"
        "        'present': 'HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS' in os.environ,\n"
        "        'value': os.environ.get('HOMEBREW_NO_UPGRADE_AUTO_UPDATES_CASKS'),\n"
        "    }),\n"
        "    encoding='utf-8',\n"
        ")\n",
        encoding="utf-8",
    )
    stub_tg.chmod(0o755)
    monkeypatch.setattr(mod.shutil, "which", lambda name: str(stub_tg) if name == "topgrade" else None)

    rc, payload = mod.run_upgrade(dry_run=True, skip_topgrade=False)
    captured = json.loads(capture_file.read_text(encoding="utf-8"))
    return rc, payload, captured


def test_upgrade_darwin_non_greedy_sets_homebrew_auto_updates_opt_out(
    tmp_path: Path,
    monkeypatch,
) -> None:
    rc, _payload, captured = _run_topgrade_env_capture(
        tmp_path,
        monkeypatch,
        system_name="Darwin",
    )
    assert rc == 0
    assert captured == {"present": True, "value": "1"}


def test_upgrade_darwin_greedy_cask_true_does_not_force_auto_updates_opt_out(
    tmp_path: Path,
    monkeypatch,
) -> None:
    rc, _payload, captured = _run_topgrade_env_capture(
        tmp_path,
        monkeypatch,
        system_name="Darwin",
        overlay_toml="[brew]\ngreedy_cask = true\n",
    )
    assert rc == 0
    assert captured == {"present": False, "value": None}


def test_upgrade_linux_does_not_set_homebrew_auto_updates_opt_out(
    tmp_path: Path,
    monkeypatch,
) -> None:
    rc, _payload, captured = _run_topgrade_env_capture(
        tmp_path,
        monkeypatch,
        system_name="Linux",
    )
    assert rc == 0
    assert captured == {"present": False, "value": None}


@pytest.mark.parametrize(
    "overlay_toml",
    [
        '[brew]\ngreedy_cask = "false"\n',
        '[brew]\ngreedy_cask = "0"\n',
        '[brew]\ngreedy_cask = "true"\n',
        "[brew]\ngreedy_cask = 1\n",
        "[brew]\ngreedy_cask = 0\n",
        'brew = "bad"\n',
        "[brew]\ngreedy_cask = false\n",
    ],
    ids=[
        "str_false",
        "str_zero",
        "str_true",
        "int_one",
        "int_zero",
        "non_dict_brew",
        "bool_false",
    ],
)
def test_upgrade_darwin_non_bool_or_false_greedy_cask_fails_closed(
    tmp_path: Path,
    monkeypatch,
    overlay_toml: str,
) -> None:
    rc, _payload, captured = _run_topgrade_env_capture(
        tmp_path,
        monkeypatch,
        system_name="Darwin",
        overlay_toml=overlay_toml,
    )
    assert rc == 0
    assert captured == {"present": True, "value": "1"}


def test_upgrade_darwin_greedy_cask_none_fails_closed(
    tmp_path: Path,
    monkeypatch,
) -> None:
    rc, _payload, captured = _run_topgrade_env_capture(
        tmp_path,
        monkeypatch,
        system_name="Darwin",
        merged_override={
            "misc": {"disable": ["skills", "antigravity_cli", "claude_code"]},
            "brew": {"greedy_cask": None},
        },
        stub_dump_toml=True,
    )
    assert rc == 0
    assert captured == {"present": True, "value": "1"}


def test_upgrade_darwin_missing_brew_table_fails_closed(
    tmp_path: Path,
    monkeypatch,
) -> None:
    rc, _payload, captured = _run_topgrade_env_capture(
        tmp_path,
        monkeypatch,
        system_name="Darwin",
        merged_override={
            "misc": {"disable": ["skills", "antigravity_cli", "claude_code"]},
        },
    )
    assert rc == 0
    assert captured == {"present": True, "value": "1"}


@pytest.mark.parametrize("preset_env", ["0", ""], ids=["zero", "empty"])
def test_upgrade_darwin_respects_existing_homebrew_auto_updates_env(
    tmp_path: Path,
    monkeypatch,
    preset_env: str,
) -> None:
    rc, _payload, captured = _run_topgrade_env_capture(
        tmp_path,
        monkeypatch,
        system_name="Darwin",
        preset_env=preset_env,
    )
    assert rc == 0
    assert captured == {"present": True, "value": preset_env}


def test_upgrade_topgrade_persists_full_log_and_keeps_stdout_summary(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    sb = _setup_clean_sandbox(tmp_path, monkeypatch)
    monkeypatch.setenv("HARNESS_PROFILE", "linux-vps")
    monkeypatch.setattr(mod.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        mod,
        "_check_core_tools",
        lambda _plat, _prof, *, strict: {"name": "core_tools", "status": "PASS", "summary": "ok"},
    )
    monkeypatch.setattr(
        mod,
        "_check_path_shadow",
        lambda _home: {"name": "path_shadow", "status": "PASS", "summary": "ok"},
    )

    overlay_cfg_dir = sb["overlay"] / "configs"
    overlay_cfg_dir.mkdir(parents=True, exist_ok=True)
    (overlay_cfg_dir / "topgrade.linux-vps.toml").write_text(
        '[misc]\ndisable = ["node", "firmware", "certbot"]\n',
        encoding="utf-8",
    )

    stub_bin = tmp_path / "bin"
    stub_bin.mkdir()
    stub_tg = stub_bin / "topgrade"
    stub_tg.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "assert os.environ.get('DEBIAN_FRONTEND') == 'noninteractive', 'missing DEBIAN_FRONTEND'\n"
        "print('=== Summary ===')\n"
        "print('pipx: OK')\n"
        "print('mise: OK')\n"
        "sys.stderr.write('STDERR_NOISE_' + ('x' * 2000) + '\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    stub_tg.chmod(0o755)
    monkeypatch.setattr(mod.shutil, "which", lambda name: str(stub_tg) if name == "topgrade" else None)

    rc, payload = mod.run_upgrade(dry_run=False, skip_topgrade=False)
    assert rc == 1
    assert payload["status"] == "failed"

    rendered = (sb["state"] / "topgrade.rendered.toml").read_text(encoding="utf-8")
    for step_name in ("containers", "self_update", "system", "node", "firmware", "certbot"):
        assert f'"{step_name}"' in rendered

    full_log = (sb["state"] / "logs" / "topgrade.last.log").read_text(encoding="utf-8")
    assert "=== Summary ===" in full_log
    assert "STDERR_NOISE_" in full_log
    assert "exit_code=1" in full_log

    disk_status = json.loads((sb["state"] / "status.json").read_text(encoding="utf-8"))
    tg_step = next(s for s in disk_status["steps"] if s["name"] == "topgrade")
    assert "=== Summary ===" in tg_step["detail"]
    assert "pipx: OK" in tg_step["detail"]
    assert "[stderr tail]" in tg_step["detail"]
    assert "[stdout tail]" in tg_step["detail"]


def test_upgrade_clean_and_inject_fail_antifakegreen(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    sb = _setup_clean_sandbox(tmp_path, monkeypatch)
    # Mock core_tools PASS so test does not depend on host tool availability
    monkeypatch.setattr(
        mod,
        "_check_core_tools",
        lambda _plat, _prof, *, strict: {"name": "core_tools", "status": "PASS", "summary": "ok"},
    )
    monkeypatch.setattr(
        mod,
        "_check_path_shadow",
        lambda _home: {"name": "path_shadow", "status": "PASS", "summary": "ok"},
    )

    rc_ok, payload_ok = mod.run_upgrade(dry_run=True, skip_topgrade=True)
    assert rc_ok == 0
    assert payload_ok["status"] == "ok"
    assert payload_ok["failed_steps"] == []
    assert (sb["state"] / "status.json").is_file()
    assert (sb["state"] / "report.html").is_file()

    # Anti-fake-green: injecting a failure MUST produce exit code 1 and status == "failed"
    rc_fail, payload_fail = mod.run_upgrade(dry_run=True, skip_topgrade=True, inject_fail="patched_cli")
    assert rc_fail == 1
    assert payload_fail["status"] == "failed"
    assert "patched_cli" in payload_fail["failed_steps"]

    disk_status = json.loads((sb["state"] / "status.json").read_text(encoding="utf-8"))
    assert disk_status["status"] == "failed"
    assert "patched_cli" in disk_status["failed_steps"]
    report_html = (sb["state"] / "report.html").read_text(encoding="utf-8")
    assert "Upgrade Failed" in report_html
    assert "patched_cli" in report_html


def test_upgrade_separates_external_receipts_from_upgrade_status(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    sb = _setup_clean_sandbox(tmp_path, monkeypatch)
    monkeypatch.setattr(
        mod,
        "_check_core_tools",
        lambda _plat, _prof, *, strict: {"name": "core_tools", "status": "PASS", "summary": "ok"},
    )
    monkeypatch.setattr(
        mod,
        "_check_path_shadow",
        lambda _home: {"name": "path_shadow", "status": "PASS", "summary": "ok"},
    )
    (sb["state"] / "receipts").mkdir()
    (sb["state"] / "receipts" / "com.vec.bali-hunsha-wechat-radar.json").write_text(
        json.dumps(
            {
                "lane": "com.vec.bali-hunsha-wechat-radar",
                "finished_at": "2026-12-26T00:00:00Z",
                "exit_code": 2,
                "summary": "owner-approved fail-closed alert",
            }
        ),
        encoding="utf-8",
    )

    rc, payload = mod.run_upgrade(dry_run=True, skip_topgrade=True)

    assert rc == 0
    assert payload["status"] == "ok"
    assert payload["upgrade_status"] == "ok"
    assert payload["external_receipts_status"] == "FAIL"
    assert payload["external_receipts"]["receipts"][0]["lane"] == "com.vec.bali-hunsha-wechat-radar"
    assert all(check["name"] != "external_receipts" for check in payload["doctor"]["checks"])


def test_upgrade_self_watcher_receipt_does_not_deadlock_upgrade_body(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    sb = _setup_clean_sandbox(tmp_path, monkeypatch)
    monkeypatch.setattr(
        mod,
        "_check_core_tools",
        lambda _plat, _prof, *, strict: {"name": "core_tools", "status": "PASS", "summary": "ok"},
    )
    monkeypatch.setattr(
        mod,
        "_check_path_shadow",
        lambda _home: {"name": "path_shadow", "status": "PASS", "summary": "ok"},
    )
    (sb["state"] / "receipts").mkdir()
    (sb["state"] / "receipts" / "com.vec.async-health-watch.json").write_text(
        json.dumps(
            {
                "lane": "com.vec.async-health-watch",
                "finished_at": "2026-12-26T00:00:00Z",
                "exit_code": 1,
                "summary": "watcher observed its own prior status",
            }
        ),
        encoding="utf-8",
    )

    rc, payload = mod.run_upgrade(dry_run=True, skip_topgrade=True)

    assert rc == 0
    assert payload["status"] == "ok"
    assert payload["external_receipts_status"] == "FAIL"


def test_doctor_strict_keeps_external_receipt_fail_closed(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    sb = _setup_clean_sandbox(tmp_path, monkeypatch)
    monkeypatch.setattr(
        mod,
        "_check_core_tools",
        lambda _plat, _prof, *, strict: {"name": "core_tools", "status": "PASS", "summary": "ok"},
    )
    monkeypatch.setattr(
        mod,
        "_check_path_shadow",
        lambda _home: {"name": "path_shadow", "status": "PASS", "summary": "ok"},
    )
    (sb["state"] / "receipts").mkdir()
    (sb["state"] / "receipts" / "com.vec.weekly-contacts-intel-sync.json").write_text(
        json.dumps(
            {
                "lane": "com.vec.weekly-contacts-intel-sync",
                "finished_at": "2026-12-26T00:00:00Z",
                "exit_code": 1,
                "summary": "manual Python.app TCC pending",
            }
        ),
        encoding="utf-8",
    )

    rc, report = mod.run_doctor(strict=True)

    assert rc == 1
    external = next(check for check in report["checks"] if check["name"] == "external_receipts")
    assert external["status"] == "FAIL"


def test_upgrade_blocks_on_stuck_homebrew_rebase(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    sb = _setup_clean_sandbox(tmp_path, monkeypatch)
    monkeypatch.setattr(mod.platform, "system", lambda: "Darwin")
    (sb["brew"] / ".git" / "rebase-merge").mkdir()

    rc, payload = mod.run_upgrade(dry_run=True, skip_topgrade=True)
    assert rc == 1
    assert payload["status"] == "failed"
    assert "preflight" in payload["failed_steps"]
    # Step 2/3 should not have run after preflight abort
    step_names = [s["name"] for s in payload["steps"]]
    assert step_names == ["preflight"]


def test_upgrade_flock_prevents_concurrent_runs(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    sb = _setup_clean_sandbox(tmp_path, monkeypatch)
    lock_path = sb["state"] / "upgrade.lock"
    with lock_path.open("w", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            rc, payload = mod.run_upgrade(dry_run=True, skip_topgrade=True)
            assert rc == 1
            assert payload["failed_steps"] == ["lock"]
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def test_upgrade_sends_single_webhook_alert_on_non_dry_run_failure(tmp_path: Path, monkeypatch) -> None:
    mod = _load_harness_module()
    _setup_clean_sandbox(tmp_path, monkeypatch)
    monkeypatch.setattr(
        mod,
        "_check_core_tools",
        lambda _plat, _prof, *, strict: {"name": "core_tools", "status": "PASS", "summary": "ok"},
    )
    monkeypatch.setattr(
        mod,
        "_check_path_shadow",
        lambda _home: {"name": "path_shadow", "status": "PASS", "summary": "ok"},
    )

    received: list[dict] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            received.append(json.loads(self.rfile.read(length).decode("utf-8")))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        monkeypatch.setenv("HARNESS_NOTIFY_WEBHOOK", f"http://127.0.0.1:{port}/hook")

        # Dry run must NOT send webhook
        rc_dry, _ = mod.run_upgrade(dry_run=True, skip_topgrade=True, inject_fail="topgrade")
        assert rc_dry == 1
        assert len(received) == 0

        # Non-dry-run failure sends exactly 1 aggregated alert
        rc_real, payload = mod.run_upgrade(dry_run=False, skip_topgrade=True, inject_fail="topgrade")
        assert rc_real == 1
        assert len(received) == 1
        assert received[0]["failed_steps"] == payload["failed_steps"]
    finally:
        server.shutdown()
        server.server_close()
