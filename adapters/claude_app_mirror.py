"""Mirror latest Claude CLI (.app bundle or standalone binary) to a stable path."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-.+].*)?$")


def _version_key(name: str) -> tuple[int, int, int, str] | None:
    match = SEMVER_RE.match(name)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)), name)


def find_latest_version(versions_dir: Path) -> Path | None:
    """Return the path to the highest SemVer entry inside versions_dir."""
    if not versions_dir.exists() or not versions_dir.is_dir():
        return None
    candidates: list[tuple[tuple[int, int, int, str], Path]] = []
    for entry in versions_dir.iterdir():
        if entry.name == "bundles" or entry.name.startswith("."):
            continue
        key = _version_key(entry.name)
        if key is None:
            continue
        if not os.path.exists(os.path.realpath(str(entry))):
            continue
        candidates.append((key, entry))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[-1][1]


def _locate_app_bundle(resolved_binary: Path) -> Path | None:
    """If resolved_binary lives inside <name>.app/Contents/MacOS/<bin>, return <name>.app."""
    parts = resolved_binary.parts
    for idx in range(len(parts) - 3):
        if (
            parts[idx].endswith(".app")
            and parts[idx + 1] == "Contents"
            and parts[idx + 2] == "MacOS"
        ):
            return Path(*parts[: idx + 1])
    return None


def _default_codesign_verify(target: Path) -> tuple[bool, str]:
    codesign_bin = shutil.which("codesign")
    if not codesign_bin:
        return True, "codesign unavailable; skipped"
    proc = subprocess.run(
        [codesign_bin, "--verify", "--deep", "--strict", str(target)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    output = (proc.stderr or proc.stdout or "").strip()
    return proc.returncode == 0, output or "codesign ok"


def _atomic_symlink(target: Path, link_path: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_link = link_path.parent / f".{link_path.name}.tmp.{os.getpid()}"
    if tmp_link.exists() or tmp_link.is_symlink():
        tmp_link.unlink()
    os.symlink(str(target), str(tmp_link))
    os.replace(str(tmp_link), str(link_path))


def mirror_claude_app(
    versions_dir: Path | None = None,
    stable_dir: Path | None = None,
    bin_link: Path | None = None,
    *,
    dry_run: bool = False,
    codesign_runner: Callable[[Path], tuple[bool, str]] | None = None,
    platform_name: str | None = None,
) -> dict[str, Any]:
    """Mirror the latest Claude CLI build to a versionless stable path.

    - If the latest version resolves into a `.app` bundle, mirrors the entire
      bundle to `<stable_dir>/claude.app`, runs `codesign --verify --deep --strict`,
      and symlinks `<bin_link>` -> `<stable_dir>/claude.app/Contents/MacOS/<exe>`.
    - If the latest version is a standalone binary, mirrors it atomically to
      `<stable_dir>/claude` and symlinks `<bin_link>` -> `<stable_dir>/claude`.
    """
    home = Path.home()
    versions_dir = versions_dir or (home / ".local" / "share" / "claude" / "versions")
    stable_dir = stable_dir or (home / ".local" / "share" / "claude" / "stable")
    bin_link = bin_link or (home / ".local" / "bin" / "claude")
    plat = (platform_name or platform.system()).lower()
    verify_codesign = codesign_runner or _default_codesign_verify

    latest = find_latest_version(versions_dir)
    if latest is None:
        return {
            "status": "skipped",
            "reason": f"No valid Claude versions found in {versions_dir}",
            "version": None,
        }

    resolved_bin = Path(os.path.realpath(str(latest)))
    if not resolved_bin.is_file():
        return {
            "status": "failed",
            "version": latest.name,
            "reason": f"Resolved target is not a file: {resolved_bin}",
        }

    app_bundle = _locate_app_bundle(resolved_bin)
    mode = "app_bundle" if app_bundle is not None else "standalone_binary"

    if mode == "app_bundle":
        assert app_bundle is not None
        rel_bin = resolved_bin.relative_to(app_bundle)
        dest_app = stable_dir / "claude.app"
        dest_bin = dest_app / rel_bin
    else:
        dest_app = None
        dest_bin = stable_dir / "claude"

    if dry_run:
        return {
            "status": "ok",
            "dry_run": True,
            "mode": mode,
            "version": latest.name,
            "source": str(app_bundle or resolved_bin),
            "destination": str(dest_app or dest_bin),
            "bin_link": str(bin_link),
            "bin_target": str(dest_bin),
        }

    stable_dir.mkdir(parents=True, exist_ok=True)
    stage_root = Path(tempfile.mkdtemp(prefix=".claude-mirror-", dir=str(stable_dir)))

    try:
        if mode == "app_bundle":
            assert app_bundle is not None and dest_app is not None
            staged_app = stage_root / "claude.app"
            shutil.copytree(app_bundle, staged_app, symlinks=True)
            verify_target = staged_app
        else:
            staged_bin = stage_root / "claude"
            shutil.copy2(resolved_bin, staged_bin)
            os.chmod(staged_bin, 0o755)
            verify_target = staged_bin

        codesign_msg = "skipped (non-darwin)"
        if plat == "darwin":
            ok, codesign_msg = verify_codesign(verify_target)
            if not ok:
                return {
                    "status": "failed",
                    "mode": mode,
                    "version": latest.name,
                    "reason": f"codesign verification failed: {codesign_msg}",
                }

        if mode == "app_bundle":
            assert dest_app is not None
            backup_app = stage_root / "claude.app.prev"
            if dest_app.exists():
                os.replace(str(dest_app), str(backup_app))
            try:
                os.replace(str(verify_target), str(dest_app))
            except Exception:
                if backup_app.exists() and not dest_app.exists():
                    os.replace(str(backup_app), str(dest_app))
                raise
        else:
            os.replace(str(verify_target), str(dest_bin))

        _atomic_symlink(dest_bin, bin_link)
        return {
            "status": "ok",
            "mode": mode,
            "version": latest.name,
            "destination": str(dest_app or dest_bin),
            "bin_link": str(bin_link),
            "bin_target": str(dest_bin),
            "codesign": codesign_msg,
        }
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)
