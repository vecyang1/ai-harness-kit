# ai-harness-kit

Deterministic, zero-LLM-budget, cross-platform AI developer harness bootstrap, configuration sync, and unified upgrade engine.

## Overview

`ai-harness-kit` is the public MIT core of a two-repository architecture:

- **Public Core (`ai-harness-kit`)**: Reusable cross-platform bootstrap script, zero-dependency Python 3 CLI (`harness`), safe upgrade adapters, base configurations, schedule templates, and contract tests.
- **Private Overlay (your private repo)**: Small declarative manifests (`machines.toml`, `brew.toml`, `mise.toml`, `gh_dmg.toml`, `adapters.toml`, `hooks-whitelist.toml`) and `chezmoi` templates referencing secrets via `op://` pointers. See `examples/private-overlay-template/`.

## Architecture

1. **Three standard foundations**: `chezmoi` (declarative dotfiles), `mise` (cross-platform runtimes and CLIs), and `topgrade` (controlled package upgrades with unsafe built-in steps disabled).
2. **Thin stdlib Python CLI (`bin/harness`)**: Handles custom lifecycles that standard package managers cannot safely express:
   - macOS `.app` bundle mirroring with strict `codesign` verification (`claude_app_mirror.py`)
   - Manifest-driven GitHub Release DMG installs with SHA-256 and running-app deferral (`gh_dmg.py`)
   - Upgrade + local patch replay + post-upgrade contract test + rollback (`patched_cli.py`)
   - Canonical `realpath`-based skill symlink distribution (`skills_sync.py`)
   - Child-process-only 1Password Service Account token injection for `chezmoi apply` (`chezmoi_1p.py`)
   - TCC-safe macOS launchd job shim and automatic external backup health receipt emitter (`launchd_shim.py`, `harness run-job <label>`)
3. **Single 03:30 daily schedule, zero Documents-folder dependencies**: All binaries, logs, lockfiles, and state live under `$HOME/.local/bin`, `$HOME/.config/ai-harness`, and `$HOME/.local/state/ai-harness` to avoid macOS TCC `rc=78` failures.
4. **Anti-fake-green contract**: Any step failure, rollback, or `doctor` failure forces top-level `status: "failed"` in `status.json`, non-zero exit code (`1`), a static HTML report (`report.html`), and an optional single aggregated webhook alert.

## Quick Start

### Public Core Only

```sh
curl -fsSL https://raw.githubusercontent.com/vecyang1/ai-harness-kit/main/bootstrap.sh | sh
```

Or from a local checkout:

```sh
./bootstrap.sh --dry-run
./bootstrap.sh --profile mac-primary
```

### With a Private Overlay

```sh
HARNESS_OVERLAY="https://github.com/example/my-harness-private.git" \
  HARNESS_PROFILE="mac-primary" \
  ./bootstrap.sh
```

For headless Linux hosts:

```sh
HARNESS_OVERLAY="https://github.com/example/my-harness-private.git" \
  HARNESS_PROFILE="linux-vps" \
  ./bootstrap.sh
```

## CLI Reference

```sh
harness doctor [--json] [--profile <profile>] [--strict]
harness upgrade [--dry-run] [--json] [--inject-fail <step>] [--skip-topgrade]
harness apply [--dry-run] [--json]
harness add <name> --type <brew|mise|gh-dmg|patched|custom> [options]
harness skills sync [--dry-run] [--source <dir>] [--targets <d1,d2>] [--json]
harness schedule <install|status|uninstall> [--dry-run] [--json]
```

## External Receipts

Out-of-band backup jobs remain decoupled from this repository. Each external job can drop a read-only JSON receipt in `~/.local/state/ai-harness/receipts/<lane>.json`:

```json
{
  "lane": "config-backup",
  "finished_at": "2026-12-17T04:05:00Z",
  "exit_code": 0,
  "max_age_hours": 36,
  "summary": "Backup verified"
}
```

`harness doctor` aggregates all receipts and flags non-zero exits or stale timestamps. `harness upgrade` keeps its scheduler verdict in `upgrade_status` and exposes the independent receipt verdict in `external_receipts_status`; this prevents an out-of-band business lane from making the upgrade body look unhealthy while preserving fail-closed operator checks.

## Testing

```sh
sh -n bootstrap.sh
python3 -m pytest -v
```

## Agentic Usage and Distributed Contribution

> Agent接入后可自行推理, 也可以完善和提交回改进。

AI coding agents can autonomously reason over this repository and are welcomed to submit improvements back upstream.

- **Autonomous Reasoning**: Agents can inspect CLI flags, JSON schemas, and test contracts to reason and execute workflows without manual intervention.
- **Distributed Contribution**: When your agent fixes an edge case, adds an adapter, or improves a workflow in real-world usage, ask your agent to run the test suite and submit a Pull Request via `gh pr create`.

## License

MIT
