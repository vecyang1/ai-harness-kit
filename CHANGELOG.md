# Changelog

## v0.1.0 - 2026-12-18

- Initial public MIT release of `ai-harness-kit`.
- Cross-platform POSIX `bootstrap.sh` supporting macOS (`arm64`/`x86_64`) and Linux (`x86_64`/`arm64`) with zero LLM budget and zero interactive prompts.
- Zero-dependency Python 3 (`3.9+` via `adapters/toml_compat.py`) `harness` CLI with `doctor`, `upgrade`, `apply`, `add`, `skills sync`, `schedule`, and `run-job`.
- Safe upgrade adapters: `topgrade` v18 schema alignment (`--no-ask-retry`, mandatory disable of `skills`/`antigravity_cli`/`claude_code`/`containers`), `claude_app_mirror`, `gh_dmg`, `patched_cli`, `skills_sync`, non-interactive `chezmoi_1p`, TCC-safe `launchd_shim`, and zero-daemon static `report.html`.
- Anti-fake-green contract enforced by unit and contract test suite (`27 passed`).
