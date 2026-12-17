# Changelog

All notable changes to `ai-harness-kit` are documented in this file.

## [0.1.0] - 2026-12-17

### Added
- POSIX `bootstrap.sh` supporting macOS and Linux, `--dry-run`, `--profile`, `--overlay`, `--kit-dir`, and `--no-schedule`.
- Zero-dependency Python 3 `bin/harness` CLI with `doctor`, `upgrade`, `apply`, `add`, `skills sync`, and `schedule` subcommands.
- Pure-stdlib TOML compatibility parser (`adapters/toml_compat.py`) with automatic Python 3.11+ `tomllib` acceleration and Python 3.10 fallback.
- Modular adapters:
  - `adapters/gh_dmg.py`: manifest-driven macOS GitHub Release DMG installer with SHA-256 verification, codesign validation, and running-process deferral.
  - `adapters/claude_app_mirror.py`: full `.app` bundle and standalone binary mirror with `codesign --verify --deep --strict`.
  - `adapters/patched_cli.py`: declarative upgrade, patch replay, contract verification, and rollback lifecycle.
  - `adapters/skills_sync.py`: canonical `realpath` symlink synchronizer resilient to multi-hop symlinks.
  - `adapters/chezmoi_1p.py`: unattended `chezmoi apply` wrapper with child-process-only 1Password Service Account token injection.
  - `adapters/report_html.py`: self-contained static HTML report generator with light/dark theme support.
- Base configurations (`configs/topgrade.base.toml`, `configs/mise.base.toml`), launchd plist template, and systemd user unit/timer templates.
- Copyable private overlay template under `examples/private-overlay-template/`.
- Unit and contract test suite under `tests/` and GitHub Actions CI matrix workflow.
