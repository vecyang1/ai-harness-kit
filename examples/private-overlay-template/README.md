# Private Overlay Template

Copy this directory into a private repository (for example `example/my-harness-private`) to declare machine-specific manifests and `chezmoi` templates without modifying `ai-harness-kit`.

## Usage

```sh
HARNESS_OVERLAY="https://github.com/example/my-harness-private.git" \
  HARNESS_PROFILE="mac-primary" \
  ./bootstrap.sh
```

## Layout

- `config.toml`: Overlay settings (1Password helper path, optional webhook endpoint, skill sync directories).
- `manifests/machines.toml`: Host inventory and profile mapping.
- `manifests/brew.toml`: macOS Homebrew formulae and casks.
- `manifests/mise.toml`: Cross-platform runtimes and CLIs managed by `mise`.
- `manifests/gh_dmg.toml`: macOS `.dmg` desktop apps fetched from GitHub Releases.
- `manifests/adapters.toml`: Custom or patched CLI lifecycles (upgrade, patch, check, rollback).
- `manifests/hooks-whitelist.toml`: Permitted LaunchAgent labels/prefixes for `harness doctor`.
- `.chezmoi.toml.tmpl`: Unattended 1Password Service Account configuration for `chezmoi`.
- `chezmoi/`: Declarative dotfile templates referencing secrets via `op://`.
