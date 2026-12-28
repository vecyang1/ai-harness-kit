"""Unit tests for skills_sync, claude_app_mirror, gh_dmg, patched_cli, and chezmoi_1p."""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

from adapters.chezmoi_1p import TOKEN_ENV_KEY, _resolve_op_token, apply_chezmoi
from adapters.claude_app_mirror import mirror_claude_app
from adapters.gh_dmg import parse_checksum_for_asset, sync_gh_dmg_apps
from adapters.patched_cli import _default_cmd_runner, run_patched_clis
from adapters.skills_sync import sync_skills


def test_skills_sync_handles_multihop_symlinks_and_repairs_broken(tmp_path: Path) -> None:
    physical_codex = tmp_path / "codex_skills"
    (physical_codex / "powerbi-skill").mkdir(parents=True)
    (physical_codex / "powerbi-skill" / "SKILL.md").write_text("# PowerBI\n", encoding="utf-8")

    source = tmp_path / "agents_skills"
    source.mkdir()
    # Direct skill in source
    (source / "direct-skill").mkdir()
    (source / "direct-skill" / "SKILL.md").write_text("# Direct\n", encoding="utf-8")
    # Multi-hop symlink in source -> physical_codex/powerbi-skill
    os.symlink(str(physical_codex / "powerbi-skill"), str(source / "powerbi-skill"))

    target = tmp_path / "gemini_skills"
    target.mkdir()
    # Target already points via intermediate symlink to same canonical realpath
    os.symlink(str(source / "powerbi-skill"), str(target / "powerbi-skill"))
    # Broken symlink at target for direct-skill
    os.symlink(str(tmp_path / "nonexistent-old"), str(target / "direct-skill"))

    res = sync_skills(source, [target], dry_run=False)
    assert res["status"] == "ok"
    assert res["unchanged"] == 1
    assert res["repaired"] == 1
    assert os.path.realpath(str(target / "powerbi-skill")) == os.path.realpath(
        str(physical_codex / "powerbi-skill")
    )
    assert os.path.realpath(str(target / "direct-skill")) == os.path.realpath(str(source / "direct-skill"))


def test_claude_app_mirror_bundle_and_standalone(tmp_path: Path) -> None:
    versions = tmp_path / "versions"
    stable = tmp_path / "stable"
    bin_link = tmp_path / "bin" / "claude"

    # Case 1: .app bundle symlink (e.g. 2.1.350 -> bundles/.../claude.app/Contents/MacOS/claude)
    bundle_exe = versions / "bundles" / "2.1.350@abc" / "claude.app" / "Contents" / "MacOS" / "claude"
    bundle_exe.parent.mkdir(parents=True)
    bundle_exe.write_text("#!/bin/sh\necho 2.1.350\n", encoding="utf-8")
    bundle_exe.chmod(0o755)
    (bundle_exe.parent.parent / "Info.plist").write_text("<plist/>", encoding="utf-8")
    os.symlink(str(bundle_exe), str(versions / "2.1.350"))

    # Bad codesign must fail without modifying bin_link
    bad = mirror_claude_app(
        versions,
        stable,
        bin_link,
        codesign_runner=lambda _p: (False, "invalid signature"),
        platform_name="Darwin",
    )
    assert bad["status"] == "failed"
    assert not bin_link.exists()

    # Valid codesign mirrors full .app bundle and links executable
    ok = mirror_claude_app(
        versions,
        stable,
        bin_link,
        codesign_runner=lambda _p: (True, "valid on disk"),
        platform_name="Darwin",
    )
    assert ok["status"] == "ok"
    assert ok["mode"] == "app_bundle"
    assert (stable / "claude.app" / "Contents" / "Info.plist").is_file()
    assert os.path.realpath(str(bin_link)) == os.path.realpath(
        str(stable / "claude.app" / "Contents" / "MacOS" / "claude")
    )

    # Case 2: newer standalone binary (2.1.351) takes precedence
    standalone = versions / "2.1.351"
    standalone.write_text("#!/bin/sh\necho 2.1.351\n", encoding="utf-8")
    standalone.chmod(0o755)
    ok2 = mirror_claude_app(
        versions,
        stable,
        bin_link,
        codesign_runner=lambda _p: (True, "valid"),
        platform_name="Darwin",
    )
    assert ok2["status"] == "ok"
    assert ok2["mode"] == "standalone_binary"
    assert ok2["version"] == "2.1.351"
    assert os.path.realpath(str(bin_link)) == os.path.realpath(str(stable / "claude"))


def test_gh_dmg_deferral_and_checksum_verification(tmp_path: Path) -> None:
    manifest = tmp_path / "gh_dmg.toml"
    manifest.write_text(
        """
[[apps]]
name = "running-app"
repo = "example/running"
asset_regex = "arm64\\\\.dmg$"
app_name = "Running.app"
process_name = "Running"

[[apps]]
name = "sample-app"
repo = "example/sample"
asset_regex = "arm64\\\\.dmg$"
checksum_regex = "SHA256SUMS"
app_name = "Sample.app"
process_name = "Sample"
""",
        encoding="utf-8",
    )

    payload_bytes = b"fake-dmg-content"
    good_sha = hashlib.sha256(payload_bytes).hexdigest()

    def fake_fetcher(repo: str) -> dict:
        return {
            "tag_name": "v1.2.3",
            "prerelease": False,
            "draft": False,
            "assets": [
                {"name": "sample-arm64.dmg", "browser_download_url": f"https://example.com/{repo}/dmg"},
                {"name": "SHA256SUMS.txt", "browser_download_url": f"https://example.com/{repo}/sums"},
            ],
        }

    def fake_downloader(url: str, dest: Path) -> Path:
        if url.endswith("/sums"):
            dest.write_text(f"{good_sha}  sample-arm64.dmg\n", encoding="utf-8")
        else:
            dest.write_bytes(payload_bytes)
        return dest

    res = sync_gh_dmg_apps(
        manifest,
        tmp_path / "state",
        dry_run=False,
        release_fetcher=fake_fetcher,
        downloader=fake_downloader,
        process_checker=lambda proc: proc == "Running",
        dmg_installer=lambda _dmg, app, _tdir, **_kw: (True, f"installed {app}"),
    )
    assert res["status"] == "ok"
    by_name = {a["name"]: a for a in res["apps"]}
    assert by_name["running-app"]["status"] == "deferred"
    assert by_name["sample-app"]["status"] == "updated"
    assert parse_checksum_for_asset(f"{good_sha}  *sample-arm64.dmg\n", "sample-arm64.dmg") == good_sha


def test_patched_cli_rollback_still_marks_failed(tmp_path: Path) -> None:
    manifest = tmp_path / "adapters.toml"
    manifest.write_text(
        """
[[patched_cli]]
name = "demo-cli"
enabled = true
platforms = ["darwin", "linux"]
upgrade_cmd = "upgrade"
patch_cmd = "patch"
check_cmd = "check"
rollback_cmd = "rollback"
""",
        encoding="utf-8",
    )

    executed: list[str] = []

    def fake_runner(cmd: str, _timeout: int) -> tuple[int, str]:
        executed.append(cmd)
        if cmd == "check":
            return 1, "contract failed"
        return 0, f"{cmd} ok"

    res = run_patched_clis(manifest, current_platform="darwin", cmd_runner=fake_runner)
    assert executed == ["upgrade", "patch", "check", "rollback"]
    assert res["status"] == "failed"
    assert res["items"][0]["rolled_back"] is True
    assert res["items"][0]["failed_stage"] == "check"


def test_patched_cli_runner_does_not_execute_shell_metacharacters(tmp_path: Path) -> None:
    marker = tmp_path / "patched-cli-shell-pwned"

    rc, output = _default_cmd_runner(
        f'{sys.executable} -c \'print("safe")\' ; touch {marker}',
        5,
    )

    assert rc == 0
    assert output == "safe"
    assert not marker.exists()


def test_chezmoi_token_command_does_not_execute_shell_metacharacters(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv(TOKEN_ENV_KEY, raising=False)
    marker = tmp_path / "chezmoi-shell-pwned"
    helper = tmp_path / "token-helper"
    helper.write_text("#!/bin/sh\n", encoding="utf-8")
    helper.chmod(0o755)

    token, source = _resolve_op_token(
        {
            "onepassword": {
                "op_env_helper": str(helper),
                "op_token_cmd": f'{sys.executable} -c \'print("token")\' ; touch {marker}',
            }
        }
    )

    assert token == "token"
    assert source == "op_token_cmd"
    assert not marker.exists()


def test_chezmoi_1p_injects_token_only_in_child_and_redacts_output(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv(TOKEN_ENV_KEY, raising=False)
    overlay = tmp_path / "overlay"
    (overlay / "chezmoi").mkdir(parents=True)
    fake_secret = "ops_test_placeholder_not_real_token_123456"
    seen_env: dict[str, str] = {}

    def fake_runner(argv: list[str], env: dict[str, str]) -> tuple[int, str]:
        seen_env.update(env)
        assert "--no-tty" in argv
        return 0, f"applied cleanly; debug={fake_secret}"

    res = apply_chezmoi(
        overlay,
        dry_run=True,
        cmd_runner=fake_runner,
        token_resolver=lambda _cfg: (fake_secret, "mock_keychain"),
        chezmoi_bin="/usr/bin/env",
    )
    assert res["status"] == "ok"
    assert res["token_injected"] is True
    assert seen_env[TOKEN_ENV_KEY] == fake_secret
    # Must never leak into parent env or returned output
    assert TOKEN_ENV_KEY not in os.environ
    assert fake_secret not in res["output"]
    assert "[REDACTED]" in res["output"]
