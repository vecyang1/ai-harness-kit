# Changelog

## Unreleased

### Security
- Execute configured patched CLI and 1Password token-helper commands as
  explicit argv lists, preventing shell metacharacters from spawning injected
  commands. Added deterministic marker-file regression tests and verification
  mapping for the RED-to-GREEN proof.

## [2026-12-28] - 2026-12-28

### Improvements
- Merge origin/main into main (`6a4079a`)

### Maintenance
- Auto-sanitize privacy files and local paths (`9ffb4ed`)

### Fixed
- `harness upgrade` now records `upgrade_status` separately from `external_receipts_status`. External business receipt failures remain visible in `status.json` and continue to fail closed in `harness doctor --strict` and Ops & Deploy digest checks, while they no longer deadlock the upgrade body or its scheduler lane.
- `merge_topgrade_config()` now unions `misc.disable` lists in order instead of letting overlays overwrite base safety disables (`containers`, `self_update`, `system`), and layers profile-specific overlays (`configs/topgrade.<profile>.toml`) after `configs/topgrade.overlay.toml`.
- `harness upgrade` now sets `DEBIAN_FRONTEND=noninteractive` by default when running `topgrade` on Linux, persists full `stdout`/`stderr` output to `logs/topgrade.last.log`, and keeps the `stdout` tail (including the `topgrade` summary) intact in `status.json` alongside a short `stderr` tail.
- `configs/systemd/ai-harness-upgrade.service.tmpl` now includes `/usr/sbin` and `/sbin` in `PATH` so Linux maintenance checks (such as `needrestart`) resolve cleanly.

## v0.1.0 - 2026-12-18

- Initial public MIT release of `ai-harness-kit`.
- Cross-platform POSIX `bootstrap.sh` supporting macOS (`arm64`/`x86_64`) and Linux (`x86_64`/`arm64`) with zero LLM budget and zero interactive prompts.
- Zero-dependency Python 3 (`3.9+` via `adapters/toml_compat.py`) `harness` CLI with `doctor`, `upgrade`, `apply`, `add`, `skills sync`, `schedule`, and `run-job`.
- Safe upgrade adapters: `topgrade` v18 schema alignment (`--no-ask-retry`, mandatory disable of `skills`/`antigravity_cli`/`claude_code`/`containers`), `claude_app_mirror`, `gh_dmg`, `patched_cli`, `skills_sync`, non-interactive `chezmoi_1p`, TCC-safe `launchd_shim`, and zero-daemon static `report.html`.
- Anti-fake-green contract enforced by unit and contract test suite (`27 passed`).
