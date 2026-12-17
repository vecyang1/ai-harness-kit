"""Canonical realpath-based skill symlink synchronizer."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def check_skills_links(dirs: list[Path]) -> dict[str, Any]:
    """Scan skill directories for broken symlinks without modifying disk."""
    broken: list[dict[str, str]] = []
    scanned_dirs: list[str] = []
    total_entries = 0

    for d in dirs:
        if not d.exists():
            continue
        scanned_dirs.append(str(d))
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith("."):
                continue
            total_entries += 1
            if entry.is_symlink():
                resolved = os.path.realpath(str(entry))
                if not os.path.exists(resolved):
                    broken.append(
                        {
                            "dir": str(d),
                            "name": entry.name,
                            "link": str(entry),
                            "target": os.readlink(entry),
                        }
                    )

    status = "FAIL" if broken else "PASS"
    return {
        "status": status,
        "scanned_dirs": scanned_dirs,
        "total_entries": total_entries,
        "broken_count": len(broken),
        "broken": broken,
    }


def sync_skills(
    source_dir: Path,
    target_dirs: list[Path],
    *,
    dry_run: bool = False,
    conflict_policy: str = "fail",
) -> dict[str, Any]:
    """Sync skill directories from one canonical physical source to targets.

    Multi-hop symlinks that resolve to the exact same canonical realpath as
    the source entry are treated as already synced (unchanged).
    """
    result: dict[str, Any] = {
        "status": "ok",
        "dry_run": dry_run,
        "source": str(source_dir),
        "targets": [str(t) for t in target_dirs],
        "synced": 0,
        "unchanged": 0,
        "repaired": 0,
        "broken": [],
        "conflicts": [],
        "errors": [],
        "actions": [],
    }

    if not source_dir.exists() or not source_dir.is_dir():
        result["status"] = "failed"
        result["errors"].append(f"Source directory does not exist: {source_dir}")
        return result

    source_real = os.path.realpath(str(source_dir))
    source_entries: list[tuple[str, Path, str]] = []

    for entry in sorted(source_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith("."):
            continue
        resolved = os.path.realpath(str(entry))
        if entry.is_symlink() and not os.path.exists(resolved):
            result["broken"].append({"path": str(entry), "target": os.readlink(entry)})
            continue
        if not os.path.isdir(resolved):
            continue
        source_entries.append((entry.name, entry, resolved))

    for target_dir in target_dirs:
        if os.path.realpath(str(target_dir)) == source_real:
            continue

        if not target_dir.exists():
            if not dry_run:
                target_dir.mkdir(parents=True, exist_ok=True)
            result["actions"].append(f"mkdir {target_dir}")

        # First detect any broken symlinks already sitting in target_dir
        if target_dir.exists():
            for existing in sorted(target_dir.iterdir(), key=lambda p: p.name):
                if existing.name.startswith("."):
                    continue
                if existing.is_symlink() and not os.path.exists(os.path.realpath(str(existing))):
                    result["broken"].append(
                        {"path": str(existing), "target": os.readlink(existing)}
                    )

        for name, src_entry, src_resolved in source_entries:
            dst = target_dir / name
            if dst.is_symlink():
                dst_resolved = os.path.realpath(str(dst))
                if os.path.exists(dst_resolved) and dst_resolved == src_resolved:
                    result["unchanged"] += 1
                    continue
                if not os.path.exists(dst_resolved):
                    # Repair broken symlink to point to canonical source entry
                    result["repaired"] += 1
                    result["actions"].append(f"repair {dst} -> {src_resolved}")
                    if not dry_run:
                        dst.unlink()
                        os.symlink(src_resolved, dst)
                    continue
                # Symlink points to a different existing real target; update to canonical source
                result["synced"] += 1
                result["actions"].append(f"relink {dst} -> {src_resolved}")
                if not dry_run:
                    dst.unlink()
                    os.symlink(src_resolved, dst)
            elif dst.exists():
                if os.path.realpath(str(dst)) == src_resolved:
                    result["unchanged"] += 1
                else:
                    result["conflicts"].append(
                        {
                            "path": str(dst),
                            "reason": "non-symlink entry exists at target",
                        }
                    )
            else:
                result["synced"] += 1
                result["actions"].append(f"symlink {dst} -> {src_resolved}")
                if not dry_run:
                    os.symlink(src_resolved, dst)

    if result["errors"]:
        result["status"] = "failed"
    elif result["conflicts"]:
        result["status"] = "warn" if conflict_policy == "warn" else "failed"
    elif result["broken"] and dry_run:
        result["status"] = "warn"

    return result
