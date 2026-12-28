"""Unattended chezmoi apply wrapper with child-process-only 1Password token injection."""

from __future__ import annotations

import os
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

TOKEN_ENV_KEY = "OP_SERVICE_ACCOUNT_TOKEN"


def _read_token_via_keyring(service: str, account: str) -> str | None:
    """Read token via non-interactive Python keyring backend if available."""
    try:
        import keyring  # type: ignore[import-not-found]

        val = keyring.get_password(service, account)
        if isinstance(val, str) and val.strip():
            return val.strip()
    except Exception:
        pass
    for py_cand in ("/usr/local/bin/python3.12", "/opt/homebrew/bin/python3.12"):
        if not (os.path.isfile(py_cand) and os.access(py_cand, os.X_OK)):
            continue
        try:
            proc = subprocess.run(
                [
                    py_cand,
                    "-c",
                    "import keyring, sys; print(keyring.get_password(sys.argv[1], sys.argv[2]) or '')",
                    service,
                    account,
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        except (subprocess.TimeoutExpired, OSError):
            continue
    return None


def _read_token_from_keychain(service: str, account: str, *, allow_security_cli: bool = False) -> str | None:
    if platform.system() != "Darwin":
        return None
    token = _read_token_via_keyring(service, account)
    if token:
        return token
    if not allow_security_cli:
        return None
    security_bin = shutil.which("security")
    if not security_bin:
        return None
    try:
        proc = subprocess.run(
            [security_bin, "find-generic-password", "-s", service, "-a", account, "-w"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    val = proc.stdout.strip()
    return val or None


def _resolve_op_token(config: dict[str, Any]) -> tuple[str | None, str]:
    """Resolve OP_SERVICE_ACCOUNT_TOKEN in memory without writing to disk."""
    existing = os.environ.get(TOKEN_ENV_KEY, "").strip()
    if existing:
        return existing, "env"

    op_cfg = config.get("onepassword", {})
    if not isinstance(op_cfg, dict):
        op_cfg = {}

    allow_sec = bool(op_cfg.get("allow_security_cli", False))
    service = str(op_cfg.get("keychain_service", "")).strip()
    account = str(op_cfg.get("keychain_account", "")).strip()
    if service and account:
        token = _read_token_from_keychain(service, account, allow_security_cli=allow_sec)
        if token:
            return token, "keychain"

    helper_raw = str(op_cfg.get("op_env_helper") or config.get("op_env_helper") or "").strip()
    if helper_raw:
        helper_path = Path(os.path.expanduser(helper_raw))
        # When paired with a local 1Password skill directory that also ships
        # service_account_keychain.py, check its configured Keychain entry
        # without invoking interactive Touch ID prompts.
        keychain_mod = helper_path.parent / "service_account_keychain.py"
        if keychain_mod.is_file() and platform.system() == "Darwin":
            try:
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        (
                            "import importlib.util, sys; "
                            "spec = importlib.util.spec_from_file_location('sak', sys.argv[1]); "
                            "m = importlib.util.module_from_spec(spec); "
                            "spec.loader.exec_module(m); "
                            "print(getattr(m, 'KEYCHAIN_SERVICE', '')); "
                            "print(getattr(m, 'KEYCHAIN_ACCOUNT', ''))"
                        ),
                        str(keychain_mod),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
                lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                if len(lines) >= 2:
                    token = _read_token_from_keychain(lines[0], lines[1])
                    if token:
                        return token, "helper_keychain"
            except Exception:
                pass
        elif helper_path.is_file() and os.access(helper_path, os.X_OK):
            # Support generic custom token-helper executable outputting token on stdout
            # when explicitly configured via op_token_cmd.
            token_cmd = str(op_cfg.get("op_token_cmd", "")).strip()
            if token_cmd:
                try:
                    argv = shlex.split(token_cmd)
                    if not argv:
                        return None, "none"
                    proc = subprocess.run(
                        argv,
                        shell=False,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=20,
                    )
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    return None, "none"
                if proc.returncode == 0 and proc.stdout.strip():
                    return proc.stdout.strip(), "op_token_cmd"

    return None, "none"


def _redact(text: str, secret: str | None) -> str:
    if not secret or not text:
        return text
    return text.replace(secret, "[REDACTED]")


def apply_chezmoi(
    overlay_dir: Path | None,
    *,
    dry_run: bool = False,
    config: dict[str, Any] | None = None,
    cmd_runner: Callable[[list[str], dict[str, str]], tuple[int, str]] | None = None,
    token_resolver: Callable[[dict[str, Any]], tuple[str | None, str]] | None = None,
    chezmoi_bin: str | None = None,
) -> dict[str, Any]:
    """Run chezmoi apply with OP_SERVICE_ACCOUNT_TOKEN injected into child env only."""
    cfg = config or {}
    binary = chezmoi_bin or shutil.which("chezmoi")
    if not binary:
        return {
            "status": "failed",
            "reason": "chezmoi binary not found in PATH",
            "token_source": "none",
        }

    source_dir: Path | None = None
    config_template: Path | None = None
    if overlay_dir is not None:
        candidate_src = overlay_dir / "chezmoi"
        if candidate_src.is_dir():
            source_dir = candidate_src
        candidate_tmpl = overlay_dir / ".chezmoi.toml.tmpl"
        if candidate_tmpl.is_file():
            config_template = candidate_tmpl

    cmd = [binary, "apply", "--no-tty"]
    if source_dir is not None:
        cmd.extend(["--source", str(source_dir)])
    if dry_run:
        cmd.extend(["--dry-run", "--verbose"])

    resolver = token_resolver or _resolve_op_token
    token, token_source = resolver(cfg)

    child_env = dict(os.environ)
    if token:
        child_env[TOKEN_ENV_KEY] = token

    def _default_run(argv: list[str], env: dict[str, str]) -> tuple[int, str]:
        proc = subprocess.run(
            argv,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        return proc.returncode, combined

    runner = cmd_runner or _default_run
    rc, output = runner(cmd, child_env)
    safe_output = _redact(output, token)

    return {
        "status": "ok" if rc == 0 else "failed",
        "exit_code": rc,
        "dry_run": dry_run,
        "source": str(source_dir) if source_dir else None,
        "has_config_template": config_template is not None,
        "token_injected": bool(token),
        "token_source": token_source,
        "output": safe_output[-2000:],
    }
