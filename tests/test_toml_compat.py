"""Tests for adapters/toml_compat.py parity between tomllib and stdlib fallback."""

from __future__ import annotations

from pathlib import Path

import pytest

from adapters.toml_compat import TOMLDecodeError, dump_toml, load_file, loads

KIT_ROOT = Path(__file__).resolve().parent.parent


SAMPLE_TOML = """
# Top-level comment
title = "ai-harness-kit"
enabled = true
retries = 3
ratio = 1.5
literal = 'no # comment inside single quotes'
escaped = "line1\\nline2\\t\\"quoted\\" # not a comment"

[misc]
disable = [
  "skills",
  "antigravity_cli", # inline comment
  "claude_code",
]
inline = { a = 1, b = "two", flag = false }

[[apps]]
name = "tool-a"
repo = "example/tool-a"
require_codesign = true

[[apps]]
name = "tool-b"
repo = "example/tool-b"
require_codesign = false
"""


def test_fallback_matches_tomllib() -> None:
    native = loads(SAMPLE_TOML, force_fallback=False)
    fallback = loads(SAMPLE_TOML, force_fallback=True)
    assert fallback == native
    assert fallback["misc"]["disable"] == ["skills", "antigravity_cli", "claude_code"]
    assert fallback["misc"]["inline"] == {"a": 1, "b": "two", "flag": False}
    assert len(fallback["apps"]) == 2
    assert fallback["apps"][1]["require_codesign"] is False


def test_all_shipped_toml_files_parse_under_both_engines() -> None:
    toml_files = sorted(KIT_ROOT.rglob("*.toml"))
    assert len(toml_files) >= 8
    for path in toml_files:
        native = load_file(path, force_fallback=False)
        fallback = load_file(path, force_fallback=True)
        assert fallback == native, f"Mismatch on {path}"


def test_dump_toml_roundtrip() -> None:
    data = {
        "misc": {
            "assume_yes": True,
            "disable": ["skills", "antigravity_cli", "claude_code"],
        },
        "brew": {"greedy_cask": False},
    }
    rendered = dump_toml(data)
    assert loads(rendered, force_fallback=False) == data
    assert loads(rendered, force_fallback=True) == data


def test_invalid_toml_raises() -> None:
    with pytest.raises(TOMLDecodeError):
        loads("broken_line_without_equals", force_fallback=True)
