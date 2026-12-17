"""TOML compatibility loader (tomllib on 3.11+, stdlib subset fallback on 3.10)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

try:
    import tomllib as _tomllib
except ModuleNotFoundError:  # pragma: no cover - Python <3.11
    _tomllib = None


class TOMLDecodeError(ValueError):
    """Raised when TOML input cannot be parsed."""


def _strip_comment(line: str) -> str:
    in_double = False
    in_single = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "#":
                return line[:idx]
    return line


def _split_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_double = False
    in_single = False
    escaped = False
    bracket_depth = 0
    brace_depth = 0
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if in_double:
            buf.append(ch)
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            buf.append(ch)
            if ch == "'":
                in_single = False
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
        elif ch == "'":
            in_single = True
            buf.append(ch)
        elif ch == "[":
            bracket_depth += 1
            buf.append(ch)
        elif ch == "]":
            bracket_depth -= 1
            buf.append(ch)
        elif ch == "{":
            brace_depth += 1
            buf.append(ch)
        elif ch == "}":
            brace_depth -= 1
            buf.append(ch)
        elif ch == sep and bracket_depth == 0 and brace_depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))
    return parts


def _unquote_basic_string(raw: str) -> str:
    body = raw[1:-1]
    out: list[str] = []
    i = 0
    n = len(body)
    escapes = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "b": "\b", "f": "\f"}
    while i < n:
        ch = body[i]
        if ch == "\\":
            i += 1
            if i >= n:
                raise TOMLDecodeError("Unterminated escape sequence in string")
            esc = body[i]
            if esc in escapes:
                out.append(escapes[esc])
            elif esc == "u" and i + 4 < n:
                out.append(chr(int(body[i + 1 : i + 5], 16)))
                i += 4
            elif esc == "U" and i + 8 < n:
                out.append(chr(int(body[i + 1 : i + 9], 16)))
                i += 8
            else:
                raise TOMLDecodeError(f"Unsupported escape \\{esc}")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _parse_key_segment(seg: str) -> str:
    seg = seg.strip()
    if not seg:
        raise TOMLDecodeError("Empty key segment")
    if seg.startswith('"') and seg.endswith('"'):
        return _unquote_basic_string(seg)
    if seg.startswith("'") and seg.endswith("'"):
        return seg[1:-1]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", seg):
        raise TOMLDecodeError(f"Invalid bare key: {seg!r}")
    return seg


def _parse_dotted_key(raw: str) -> list[str]:
    return [_parse_key_segment(part) for part in _split_top_level(raw, ".")]


def _parse_value(raw: str) -> Any:
    val = raw.strip()
    if not val:
        raise TOMLDecodeError("Empty value")
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        return _unquote_basic_string(val)
    if val.startswith("'") and val.endswith("'") and len(val) >= 2:
        return val[1:-1]
    if val == "true":
        return True
    if val == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        items: list[Any] = []
        for elem in _split_top_level(inner, ","):
            cleaned = elem.strip()
            if not cleaned:
                continue
            items.append(_parse_value(cleaned))
        return items
    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        table: dict[str, Any] = {}
        if not inner:
            return table
        for entry in _split_top_level(inner, ","):
            cleaned = entry.strip()
            if not cleaned:
                continue
            kv = _split_top_level(cleaned, "=")
            if len(kv) != 2:
                raise TOMLDecodeError(f"Invalid inline table entry: {cleaned!r}")
            keys = _parse_dotted_key(kv[0])
            target = table
            for k in keys[:-1]:
                target = target.setdefault(k, {})
            target[keys[-1]] = _parse_value(kv[1])
        return table
    int_candidate = val.replace("_", "")
    if re.fullmatch(r"[+-]?[0-9]+", int_candidate):
        return int(int_candidate, 10)
    if re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", int_candidate):
        return float(int_candidate)
    raise TOMLDecodeError(f"Unsupported TOML value: {val!r}")


def _bracket_balance(text: str) -> int:
    in_double = False
    in_single = False
    escaped = False
    depth = 0
    for ch in text:
        if escaped:
            escaped = False
            continue
        if in_double:
            if ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
            continue
        if in_single:
            if ch == "'":
                in_single = False
            continue
        if ch == '"':
            in_double = True
        elif ch == "'":
            in_single = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return depth


def _ensure_table(root: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    cur: Any = root
    for k in keys:
        if k not in cur:
            cur[k] = {}
        cur = cur[k]
        if isinstance(cur, list):
            if not cur or not isinstance(cur[-1], dict):
                raise TOMLDecodeError(f"Invalid table path segment: {k}")
            cur = cur[-1]
        elif not isinstance(cur, dict):
            raise TOMLDecodeError(f"Key {k!r} already defined as non-table")
    return cur


def _fallback_loads(text: str) -> dict[str, Any]:
    root: dict[str, Any] = {}
    current: dict[str, Any] = root
    lines = text.splitlines()
    idx = 0
    total = len(lines)

    while idx < total:
        raw_line = _strip_comment(lines[idx]).strip()
        idx += 1
        if not raw_line:
            continue

        if raw_line.startswith("[[") and raw_line.endswith("]]"):
            keys = _parse_dotted_key(raw_line[2:-2])
            parent = _ensure_table(root, keys[:-1])
            leaf = keys[-1]
            arr = parent.setdefault(leaf, [])
            if not isinstance(arr, list):
                raise TOMLDecodeError(f"Key {leaf!r} is not an array of tables")
            new_table: dict[str, Any] = {}
            arr.append(new_table)
            current = new_table
            continue

        if raw_line.startswith("[") and raw_line.endswith("]"):
            keys = _parse_dotted_key(raw_line[1:-1])
            current = _ensure_table(root, keys)
            continue

        kv = _split_top_level(raw_line, "=")
        if len(kv) < 2:
            raise TOMLDecodeError(f"Expected key = value, got: {raw_line!r}")
        key_part = kv[0]
        val_part = "=".join(kv[1:]).strip()

        while _bracket_balance(val_part) > 0:
            if idx >= total:
                raise TOMLDecodeError(f"Unclosed bracket/brace for key {key_part.strip()!r}")
            next_line = _strip_comment(lines[idx]).strip()
            idx += 1
            if next_line:
                val_part = f"{val_part} {next_line}"

        keys = _parse_dotted_key(key_part)
        target = _ensure_table(current, keys[:-1])
        leaf = keys[-1]
        if leaf in target:
            raise TOMLDecodeError(f"Duplicate key: {leaf!r}")
        target[leaf] = _parse_value(val_part)

    return root


def loads(text: str, *, force_fallback: bool = False) -> dict[str, Any]:
    """Parse TOML string using tomllib when available, else stdlib fallback."""
    if not force_fallback and _tomllib is not None:
        try:
            return _tomllib.loads(text)
        except Exception as exc:
            raise TOMLDecodeError(str(exc)) from exc
    return _fallback_loads(text)


def load_file(path: Path, *, force_fallback: bool = False) -> dict[str, Any]:
    """Read and parse a TOML file."""
    return loads(path.read_text(encoding="utf-8"), force_fallback=force_fallback)


def format_toml_value(value: Any) -> str:
    """Serialize a primitive/array/inline-table value to valid TOML."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        escaped = (
            value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        return f'"{escaped}"'
    if isinstance(value, list):
        return "[" + ", ".join(format_toml_value(v) for v in value) + "]"
    if isinstance(value, dict):
        items = ", ".join(f"{k} = {format_toml_value(v)}" for k, v in value.items())
        return "{ " + items + " }"
    raise TypeError(f"Unsupported TOML value type: {type(value).__name__}")


def dump_toml(data: dict[str, Any]) -> str:
    """Serialize a flat/nested dict (with optional array-of-tables) into TOML."""
    lines: list[str] = []

    def _emit_table(prefix: list[str], tbl: dict[str, Any]) -> None:
        scalars: list[tuple[str, Any]] = []
        subtables: list[tuple[str, dict[str, Any]]] = []
        table_arrays: list[tuple[str, list[dict[str, Any]]]] = []

        for k, v in tbl.items():
            if isinstance(v, dict):
                subtables.append((k, v))
            elif isinstance(v, list) and v and all(isinstance(i, dict) for i in v):
                table_arrays.append((k, v))
            else:
                scalars.append((k, v))

        if prefix and (scalars or (not subtables and not table_arrays)):
            lines.append(f"[{'.'.join(prefix)}]")
        for k, v in scalars:
            lines.append(f"{k} = {format_toml_value(v)}")
        if scalars:
            lines.append("")

        for k, sub in subtables:
            _emit_table([*prefix, k], sub)

        for k, arr in table_arrays:
            header = ".".join([*prefix, k])
            for item in arr:
                lines.append(f"[[{header}]]")
                for ik, iv in item.items():
                    lines.append(f"{ik} = {format_toml_value(iv)}")
                lines.append("")

    _emit_table([], data)
    return "\n".join(lines).rstrip() + "\n"
