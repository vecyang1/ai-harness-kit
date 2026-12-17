#!/bin/sh
set -eu

# ai-harness-kit cross-platform POSIX bootstrap script.
# Zero LLM budget, zero interactive prompts, idempotent on macOS and Linux.

DRY_RUN="${HARNESS_DRY_RUN:-0}"
PROFILE="${HARNESS_PROFILE:-}"
OVERLAY="${HARNESS_OVERLAY:-}"
KIT_DIR="${HARNESS_KIT_DIR:-$HOME/.local/share/ai-harness/kit}"
KIT_REPO="${HARNESS_KIT_REPO:-https://github.com/vecyang1/ai-harness-kit.git}"
NO_SCHEDULE="${HARNESS_NO_SCHEDULE:-0}"
OVERLAY_DIR="${HARNESS_OVERLAY_DIR:-$HOME/.local/share/ai-harness/overlay}"
CONFIG_DIR="${HARNESS_CONFIG_DIR:-$HOME/.config/ai-harness}"
STATE_DIR="${HARNESS_STATE_DIR:-$HOME/.local/state/ai-harness}"
LOCAL_BIN="$HOME/.local/bin"

usage() {
  cat <<'EOF'
Usage: bootstrap.sh [options]

Options:
  --dry-run                         Print planned actions without mutating system
  --profile <profile>               mac-primary | mac-secondary | linux-vps | minimal-cli
  --overlay <git-url-or-local-path> Private overlay repository URL or local directory
  --kit-dir <dir>                   Install destination for ai-harness-kit
  --no-schedule                     Skip installing the 03:30 daily schedule
  -h, --help                        Show this help text

Environment variables:
  HARNESS_PROFILE, HARNESS_OVERLAY, HARNESS_KIT_DIR, HARNESS_KIT_REPO, HARNESS_NO_SCHEDULE
EOF
}

log_info() {
  printf '[bootstrap] %s\n' "$1"
}

log_warn() {
  printf '[bootstrap][WARN] %s\n' "$1" >&2
}

run_cmd() {
  if [ "$DRY_RUN" = "1" ]; then
    printf '[dry-run] %s\n' "$*"
    return 0
  fi
  "$@"
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run)
      DRY_RUN="1"
      shift
      ;;
    --profile)
      [ "$#" -ge 2 ] || { log_warn "--profile requires a value"; exit 2; }
      PROFILE="$2"
      shift 2
      ;;
    --overlay)
      [ "$#" -ge 2 ] || { log_warn "--overlay requires a value"; exit 2; }
      OVERLAY="$2"
      shift 2
      ;;
    --kit-dir)
      [ "$#" -ge 2 ] || { log_warn "--kit-dir requires a value"; exit 2; }
      KIT_DIR="$2"
      shift 2
      ;;
    --no-schedule)
      NO_SCHEDULE="1"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      log_warn "Unknown option: $1"
      usage
      exit 2
      ;;
  esac
done

OS_NAME="$(uname -s)"
ARCH_RAW="$(uname -m)"
case "$ARCH_RAW" in
  arm64|aarch64) ARCH_NORM="arm64" ;;
  x86_64|amd64)  ARCH_NORM="x86_64" ;;
  *)             ARCH_NORM="$ARCH_RAW" ;;
esac

if [ -z "$PROFILE" ]; then
  if [ "$OS_NAME" = "Darwin" ]; then
    PROFILE="mac-primary"
  else
    PROFILE="linux-vps"
  fi
fi

case "$PROFILE" in
  mac-primary|mac-secondary|linux-vps|minimal-cli) ;;
  *)
    log_warn "Unsupported profile: $PROFILE"
    exit 2
    ;;
esac

log_info "Detected OS=$OS_NAME ARCH=$ARCH_NORM PROFILE=$PROFILE DRY_RUN=$DRY_RUN"

PATH="$LOCAL_BIN:/opt/homebrew/bin:/usr/local/bin:$PATH"
export PATH

# Ensure base user directories exist (never inside macOS TCC-protected Documents).
run_cmd mkdir -p "$LOCAL_BIN" "$CONFIG_DIR" "$STATE_DIR/logs" "$STATE_DIR/receipts"

install_macos_tools() {
  if ! command -v brew >/dev/null 2>&1; then
    log_warn "Homebrew not found in PATH. Install Homebrew first on macOS."
    return 1
  fi
  for pkg in chezmoi mise topgrade; do
    if command -v "$pkg" >/dev/null 2>&1; then
      log_info "Found $pkg: $(command -v "$pkg")"
    else
      log_info "Installing $pkg via Homebrew"
      run_cmd brew install "$pkg"
    fi
  done
}

install_linux_tools() {
  if command -v chezmoi >/dev/null 2>&1; then
    log_info "Found chezmoi: $(command -v chezmoi)"
  else
    log_info "Installing chezmoi to $LOCAL_BIN (no sudo)"
    if [ "$DRY_RUN" = "1" ]; then
      printf '[dry-run] sh -c "$(curl -fsLS get.chezmoi.io)" -- -b %s\n' "$LOCAL_BIN"
    else
      sh -c "$(curl -fsLS get.chezmoi.io)" -- -b "$LOCAL_BIN"
    fi
  fi

  if command -v mise >/dev/null 2>&1; then
    log_info "Found mise: $(command -v mise)"
  else
    log_info "Installing mise to $LOCAL_BIN (no sudo)"
    if [ "$DRY_RUN" = "1" ]; then
      printf '[dry-run] MISE_INSTALL_PATH=%s/mise curl -fsSL https://mise.run | sh\n' "$LOCAL_BIN"
    else
      MISE_INSTALL_PATH="$LOCAL_BIN/mise" sh -c 'curl -fsSL https://mise.run | sh'
    fi
  fi

  if command -v topgrade >/dev/null 2>&1; then
    log_info "Found topgrade: $(command -v topgrade)"
  else
    log_info "Attempting sudo-free topgrade install to $LOCAL_BIN"
    if [ "$DRY_RUN" = "1" ]; then
      printf '[dry-run] install topgrade prebuilt binary for linux/%s into %s\n' "$ARCH_NORM" "$LOCAL_BIN"
    else
      TG_OK=0
      if [ "$ARCH_NORM" = "x86_64" ]; then
        TG_TARGET="x86_64-unknown-linux-gnu"
      elif [ "$ARCH_NORM" = "arm64" ]; then
        TG_TARGET="aarch64-unknown-linux-gnu"
      else
        TG_TARGET=""
      fi
      if [ -n "$TG_TARGET" ] && command -v curl >/dev/null 2>&1 && command -v tar >/dev/null 2>&1; then
        TG_TMP="$(mktemp -d)"
        TG_URL="$(curl -fsSL https://api.github.com/repos/topgrade-rs/topgrade/releases/latest 2>/dev/null \
          | grep -o "https://[^\"]*${TG_TARGET}[^\"]*\\.tar\\.gz" | head -n 1 || true)"
        if [ -n "$TG_URL" ] && curl -fsSL "$TG_URL" -o "$TG_TMP/topgrade.tar.gz" 2>/dev/null; then
          if tar -xzf "$TG_TMP/topgrade.tar.gz" -C "$TG_TMP" 2>/dev/null && [ -f "$TG_TMP/topgrade" ]; then
            mv "$TG_TMP/topgrade" "$LOCAL_BIN/topgrade"
            chmod 0755 "$LOCAL_BIN/topgrade"
            TG_OK=1
          fi
        fi
        rm -rf "$TG_TMP"
      fi
      if [ "$TG_OK" = "0" ]; then
        log_warn "topgrade prebuilt binary unavailable or download failed; continuing without topgrade (harness doctor will report WARN)"
      fi
    fi
  fi
}

if [ "$OS_NAME" = "Darwin" ]; then
  install_macos_tools
elif [ "$OS_NAME" = "Linux" ]; then
  install_linux_tools
else
  log_warn "Unsupported OS: $OS_NAME"
  exit 1
fi

# Detect whether bootstrap.sh is executing from a local kit checkout.
SCRIPT_SRC_DIR=""
if [ -f "$0" ]; then
  CANDIDATE_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
  if [ -f "$CANDIDATE_DIR/bin/harness" ]; then
    SCRIPT_SRC_DIR="$CANDIDATE_DIR"
  fi
fi

# Sync kit into KIT_DIR.
if [ -n "$SCRIPT_SRC_DIR" ]; then
  if [ "$SCRIPT_SRC_DIR" != "$KIT_DIR" ]; then
    log_info "Syncing local kit from $SCRIPT_SRC_DIR to $KIT_DIR"
    run_cmd mkdir -p "$KIT_DIR"
    if [ "$DRY_RUN" = "1" ]; then
      printf '[dry-run] copy kit files from %s to %s\n' "$SCRIPT_SRC_DIR" "$KIT_DIR"
    else
      for sub in bin adapters configs examples LICENSE README.md CHANGELOG.md bootstrap.sh; do
        if [ -e "$SCRIPT_SRC_DIR/$sub" ]; then
          rm -rf "$KIT_DIR/$sub"
          cp -R "$SCRIPT_SRC_DIR/$sub" "$KIT_DIR/$sub"
        fi
      done
    fi
  else
    log_info "Kit already resides at $KIT_DIR"
  fi
else
  if [ -d "$KIT_DIR/.git" ]; then
    log_info "Updating existing kit checkout in $KIT_DIR"
    run_cmd git -C "$KIT_DIR" pull --ff-only
  else
    log_info "Cloning kit from $KIT_REPO into $KIT_DIR"
    run_cmd mkdir -p "$(dirname "$KIT_DIR")"
    run_cmd git clone "$KIT_REPO" "$KIT_DIR"
  fi
fi

run_cmd chmod 0755 "$KIT_DIR/bin/harness"
log_info "Linking $LOCAL_BIN/harness -> $KIT_DIR/bin/harness"
run_cmd ln -sfn "$KIT_DIR/bin/harness" "$LOCAL_BIN/harness"

# Sync optional private overlay (local path or git URL).
RESOLVED_OVERLAY=""
if [ -n "$OVERLAY" ]; then
  if [ -d "$OVERLAY" ]; then
    ABS_OVERLAY="$(CDPATH= cd -- "$OVERLAY" && pwd)"
    if [ "$ABS_OVERLAY" != "$OVERLAY_DIR" ]; then
      log_info "Linking local overlay $ABS_OVERLAY -> $OVERLAY_DIR"
      run_cmd mkdir -p "$(dirname "$OVERLAY_DIR")"
      run_cmd ln -sfn "$ABS_OVERLAY" "$OVERLAY_DIR"
    fi
    RESOLVED_OVERLAY="$OVERLAY_DIR"
  else
    if [ -d "$OVERLAY_DIR/.git" ]; then
      log_info "Updating overlay checkout in $OVERLAY_DIR"
      run_cmd git -C "$OVERLAY_DIR" pull --ff-only
    else
      log_info "Cloning overlay $OVERLAY into $OVERLAY_DIR"
      run_cmd mkdir -p "$(dirname "$OVERLAY_DIR")"
      run_cmd git clone "$OVERLAY" "$OVERLAY_DIR"
    fi
    RESOLVED_OVERLAY="$OVERLAY_DIR"
  fi
fi

# Persist machine metadata JSON.
BOOTSTRAPPED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
MACHINE_JSON="$CONFIG_DIR/machine.json"
if [ "$DRY_RUN" = "1" ]; then
  printf '[dry-run] write %s (profile=%s, kit_dir=%s, overlay_dir=%s)\n' \
    "$MACHINE_JSON" "$PROFILE" "$KIT_DIR" "$RESOLVED_OVERLAY"
else
  cat >"$MACHINE_JSON" <<EOF
{
  "profile": "$PROFILE",
  "os": "$OS_NAME",
  "arch": "$ARCH_NORM",
  "kit_dir": "$KIT_DIR",
  "overlay_dir": "$RESOLVED_OVERLAY",
  "bootstrapped_at": "$BOOTSTRAPPED_AT"
}
EOF
fi

# Configure 03:30 schedule unless --no-schedule.
if [ "$NO_SCHEDULE" = "1" ]; then
  log_info "Skipping schedule installation (--no-schedule)"
else
  if [ "$DRY_RUN" = "1" ]; then
    printf '[dry-run] %s schedule install --dry-run\n' "$LOCAL_BIN/harness"
  else
    "$LOCAL_BIN/harness" schedule install
  fi
fi

# Final doctor verification.
if [ "$DRY_RUN" = "1" ]; then
  if [ -x "$KIT_DIR/bin/harness" ]; then
    HARNESS_PROFILE="$PROFILE" "$KIT_DIR/bin/harness" doctor || true
  elif [ -n "$SCRIPT_SRC_DIR" ] && [ -x "$SCRIPT_SRC_DIR/bin/harness" ]; then
    HARNESS_PROFILE="$PROFILE" "$SCRIPT_SRC_DIR/bin/harness" doctor || true
  else
    printf '[dry-run] %s doctor\n' "$LOCAL_BIN/harness"
  fi
else
  "$LOCAL_BIN/harness" doctor
fi
