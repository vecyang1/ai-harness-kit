"""Manifest-driven macOS GitHub Release DMG installer and updater."""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Callable

from adapters.toml_compat import load_file


def _default_release_fetcher(repo: str) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "ai-harness-kit/0.1",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _default_download_file(url: str, dest: Path) -> Path:
    headers = {"User-Agent": "ai-harness-kit/0.1"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=180) as resp, dest.open("wb") as handle:
        shutil.copyfileobj(resp, handle)
    return dest


def _default_process_running(process_name: str) -> bool:
    pgrep = shutil.which("pgrep")
    if not pgrep:
        return False
    proc = subprocess.run(
        [pgrep, "-x", process_name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
        timeout=10,
    )
    return proc.returncode == 0


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_checksum_for_asset(checksum_text: str, asset_name: str) -> str | None:
    """Extract expected SHA-256 hex digest for asset_name from a SHA256SUMS file."""
    for line in checksum_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        digest = parts[0].lower()
        filename = parts[-1].lstrip("*")
        if re.fullmatch(r"[0-9a-f]{64}", digest) and (
            filename == asset_name or Path(filename).name == asset_name
        ):
            return digest
    return None


def _read_installed_app_version(app_path: Path) -> str | None:
    info_plist = app_path / "Contents" / "Info.plist"
    if not info_plist.is_file():
        return None
    try:
        with info_plist.open("rb") as handle:
            data = plistlib.load(handle)
        version = data.get("CFBundleShortVersionString") or data.get("CFBundleVersion")
        return str(version) if version else None
    except Exception:
        return None


def _default_install_dmg(
    dmg_path: Path,
    app_name: str,
    target_dir: Path,
    *,
    require_codesign: bool = True,
) -> tuple[bool, str]:
    hdiutil = shutil.which("hdiutil")
    if not hdiutil:
        return False, "hdiutil not available on this host"

    attach = subprocess.run(
        [hdiutil, "attach", "-nobrowse", "-readonly", "-plist", str(dmg_path)],
        capture_output=True,
        check=False,
        timeout=120,
    )
    if attach.returncode != 0:
        return False, f"hdiutil attach failed: {attach.stderr.decode('utf-8', 'replace').strip()}"

    mount_point: Path | None = None
    try:
        plist_data = plistlib.loads(attach.stdout)
        for entity in plist_data.get("system-entities", []):
            mp = entity.get("mount-point")
            if mp:
                mount_point = Path(mp)
                break
        if mount_point is None:
            return False, "No mount-point found in hdiutil plist output"

        src_app = mount_point / app_name
        if not src_app.exists():
            matches = list(mount_point.glob("*.app"))
            if not matches:
                return False, f"{app_name} not found in mounted DMG {mount_point}"
            src_app = matches[0]

        if require_codesign:
            codesign = shutil.which("codesign")
            if codesign:
                verify = subprocess.run(
                    [codesign, "--verify", "--deep", "--strict", str(src_app)],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=60,
                )
                if verify.returncode != 0:
                    return False, f"codesign verify failed: {(verify.stderr or verify.stdout).strip()}"

        target_dir.mkdir(parents=True, exist_ok=True)
        dest_app = target_dir / app_name
        stage_dir = Path(tempfile.mkdtemp(prefix=".gh-dmg-", dir=str(target_dir)))
        try:
            staged_app = stage_dir / app_name
            shutil.copytree(src_app, staged_app, symlinks=True)
            backup_app = stage_dir / f"{app_name}.prev"
            if dest_app.exists():
                os.replace(str(dest_app), str(backup_app))
            try:
                os.replace(str(staged_app), str(dest_app))
            except Exception:
                if backup_app.exists() and not dest_app.exists():
                    os.replace(str(backup_app), str(dest_app))
                raise
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
        return True, f"Installed {app_name} to {dest_app}"
    finally:
        if mount_point is not None:
            subprocess.run(
                [hdiutil, "detach", "-quiet", str(mount_point)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=30,
            )


def _normalize_tag(tag: str) -> str:
    return tag.lstrip("vV").strip()


def sync_gh_dmg_apps(
    manifest_path: Path,
    state_dir: Path,
    *,
    dry_run: bool = False,
    release_fetcher: Callable[[str], dict[str, Any]] | None = None,
    downloader: Callable[[str, Path], Path] | None = None,
    process_checker: Callable[[str], bool] | None = None,
    dmg_installer: Callable[..., tuple[bool, str]] | None = None,
) -> dict[str, Any]:
    """Process all macOS DMG apps declared in manifests/gh_dmg.toml."""
    if not manifest_path.is_file():
        return {"status": "skipped", "reason": f"Manifest not found: {manifest_path}", "apps": []}

    data = load_file(manifest_path)
    apps = data.get("apps", [])
    if not apps:
        return {"status": "skipped", "reason": "No [[apps]] entries declared", "apps": []}

    fetcher = release_fetcher or _default_release_fetcher
    download = downloader or _default_download_file
    is_running = process_checker or _default_process_running
    install_dmg = dmg_installer or _default_install_dmg

    state_file = state_dir / "gh-dmg-state.json"
    recorded_tags: dict[str, str] = {}
    if state_file.is_file():
        try:
            recorded_tags = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            recorded_tags = {}

    results: list[dict[str, Any]] = []
    any_failed = False

    for entry in apps:
        name = str(entry.get("name", "")).strip()
        if not name or entry.get("enabled", True) is False:
            continue

        repo = str(entry.get("repo", "")).strip()
        asset_regex = str(entry.get("asset_regex", "")).strip()
        app_name = str(entry.get("app_name", f"{name}.app")).strip()
        process_name = str(entry.get("process_name") or Path(app_name).stem).strip()
        target_dir = Path(os.path.expanduser(str(entry.get("target_dir", "/Applications"))))
        checksum_regex = str(entry.get("checksum_regex", "")).strip()
        require_codesign = bool(entry.get("require_codesign", True))

        if not repo or not asset_regex:
            any_failed = True
            results.append(
                {"name": name, "status": "failed", "reason": "Missing repo or asset_regex"}
            )
            continue

        if is_running(process_name):
            results.append(
                {
                    "name": name,
                    "status": "deferred",
                    "reason": f"Process '{process_name}' is currently running",
                }
            )
            continue

        try:
            release = fetcher(repo)
        except Exception as exc:
            any_failed = True
            results.append({"name": name, "status": "failed", "reason": f"Release fetch failed: {exc}"})
            continue

        if release.get("prerelease") or release.get("draft"):
            results.append({"name": name, "status": "skipped", "reason": "Latest release is draft/prerelease"})
            continue

        tag = str(release.get("tag_name", "")).strip()
        assets = release.get("assets", []) or []
        matched = None
        checksum_asset = None
        for asset in assets:
            aname = str(asset.get("name", ""))
            if matched is None and re.search(asset_regex, aname):
                matched = asset
            if checksum_regex and checksum_asset is None and re.search(checksum_regex, aname):
                checksum_asset = asset

        if matched is None:
            any_failed = True
            results.append(
                {
                    "name": name,
                    "status": "failed",
                    "tag": tag,
                    "reason": f"No asset matched regex {asset_regex!r}",
                }
            )
            continue

        installed_ver = _read_installed_app_version(target_dir / app_name)
        if (target_dir / app_name).exists() and (
            recorded_tags.get(name) == tag
            or (installed_ver and _normalize_tag(installed_ver) == _normalize_tag(tag))
        ):
            results.append(
                {
                    "name": name,
                    "status": "up_to_date",
                    "tag": tag,
                    "asset": matched.get("name"),
                }
            )
            continue

        if dry_run:
            results.append(
                {
                    "name": name,
                    "status": "dry_run",
                    "tag": tag,
                    "asset": matched.get("name"),
                    "target": str(target_dir / app_name),
                }
            )
            continue

        with tempfile.TemporaryDirectory(prefix="harness-dmg-") as tmp:
            tmp_dir = Path(tmp)
            asset_name = str(matched["name"])
            dmg_dest = tmp_dir / asset_name
            try:
                download(str(matched["browser_download_url"]), dmg_dest)
                if checksum_asset is not None:
                    sum_dest = tmp_dir / str(checksum_asset["name"])
                    download(str(checksum_asset["browser_download_url"]), sum_dest)
                    expected = parse_checksum_for_asset(
                        sum_dest.read_text(encoding="utf-8", errors="replace"),
                        asset_name,
                    )
                    if not expected:
                        raise ValueError(f"Checksum entry for {asset_name} not found in {checksum_asset['name']}")
                    actual = _sha256_file(dmg_dest)
                    if actual.lower() != expected.lower():
                        raise ValueError(f"SHA-256 mismatch: expected {expected}, got {actual}")

                ok, msg = install_dmg(
                    dmg_dest,
                    app_name,
                    target_dir,
                    require_codesign=require_codesign,
                )
                if not ok:
                    any_failed = True
                    results.append({"name": name, "status": "failed", "tag": tag, "reason": msg})
                else:
                    recorded_tags[name] = tag
                    results.append({"name": name, "status": "updated", "tag": tag, "summary": msg})
            except Exception as exc:
                any_failed = True
                results.append({"name": name, "status": "failed", "tag": tag, "reason": str(exc)})

    if not dry_run and recorded_tags:
        state_dir.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps(recorded_tags, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return {
        "status": "failed" if any_failed else "ok",
        "dry_run": dry_run,
        "apps": results,
    }
