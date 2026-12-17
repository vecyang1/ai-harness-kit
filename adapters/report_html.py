"""Zero-daemon static HTML report renderer for ai-harness-kit."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any


def _badge(status: str) -> str:
    norm = status.upper()
    if norm in {"OK", "PASS", "UPDATED", "UP_TO_DATE"}:
        cls = "badge-pass"
    elif norm in {"WARN", "DEFERRED", "SKIPPED", "DRY_RUN"}:
        cls = "badge-warn"
    else:
        cls = "badge-fail"
    return f'<span class="badge {cls}">{html.escape(norm)}</span>'


def render_report_html(status_data: dict[str, Any]) -> str:
    """Render a self-contained, high-contrast HTML5 report with light/dark support."""
    run_id = html.escape(str(status_data.get("run_id", "unknown")))
    overall = str(status_data.get("status", "failed")).lower()
    started = html.escape(str(status_data.get("started_at", "")))
    finished = html.escape(str(status_data.get("finished_at", "")))
    dry_run = bool(status_data.get("dry_run", False))
    failed_steps = list(status_data.get("failed_steps", []))
    steps = list(status_data.get("steps", []))
    doctor = status_data.get("doctor") or {}
    doctor_checks = list(doctor.get("checks", []))

    banner_cls = "banner-pass" if overall == "ok" and not failed_steps else "banner-fail"
    banner_title = "Upgrade Passed" if banner_cls == "banner-pass" else "Upgrade Failed"
    if dry_run:
        banner_title += " (Dry Run)"

    failed_html = ""
    if failed_steps:
        items = "".join(f"<li><code>{html.escape(str(s))}</code></li>" for s in failed_steps)
        failed_html = (
            '<section class="card alert-card">'
            "<h2>Failed Steps</h2>"
            f"<ul>{items}</ul>"
            "</section>"
        )

    step_rows: list[str] = []
    for step in steps:
        name = html.escape(str(step.get("name", "")))
        st = str(step.get("status", "failed"))
        rc = html.escape(str(step.get("exit_code", "")))
        dur = html.escape(str(step.get("duration_ms", 0)))
        summary = html.escape(str(step.get("summary", "")))
        step_rows.append(
            "<tr>"
            f"<td><code>{name}</code></td>"
            f"<td>{_badge(st)}</td>"
            f"<td class=\"num\">{rc}</td>"
            f"<td class=\"num\">{dur} ms</td>"
            f"<td>{summary}</td>"
            "</tr>"
        )

    doctor_rows: list[str] = []
    for chk in doctor_checks:
        cname = html.escape(str(chk.get("name", "")))
        cst = str(chk.get("status", "FAIL"))
        csum = html.escape(str(chk.get("summary", "")))
        doctor_rows.append(
            "<tr>"
            f"<td><code>{cname}</code></td>"
            f"<td>{_badge(cst)}</td>"
            f"<td>{csum}</td>"
            "</tr>"
        )

    steps_tbody = "\n".join(step_rows) or '<tr><td colspan="5">No steps recorded.</td></tr>'
    doctor_tbody = "\n".join(doctor_rows) or '<tr><td colspan="3">No doctor checks recorded.</td></tr>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>AI Harness Report - {run_id}</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f7f8fa;
      --surface: #ffffff;
      --border: #d8dee4;
      --text: #1f2328;
      --muted: #59636e;
      --pass-bg: #dafbe1;
      --pass-fg: #116329;
      --warn-bg: #fff8c5;
      --warn-fg: #7d4e00;
      --fail-bg: #ffebe9;
      --fail-fg: #a40e26;
      --code-bg: #eff1f3;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0d1117;
        --surface: #161b22;
        --border: #30363d;
        --text: #e6edf3;
        --muted: #8b949e;
        --pass-bg: #12261e;
        --pass-fg: #56d364;
        --warn-bg: #2e2410;
        --warn-fg: #e3b341;
        --fail-bg: #321619;
        --fail-fg: #ff7b72;
        --code-bg: #21262d;
      }}
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 24px 16px;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      line-height: 1.5;
    }}
    main {{
      max-width: 980px;
      margin: 0 auto;
      display: grid;
      gap: 20px;
    }}
    .banner {{
      padding: 18px 20px;
      border-radius: 10px;
      border: 1px solid var(--border);
    }}
    .banner-pass {{ background: var(--pass-bg); color: var(--pass-fg); border-color: var(--pass-fg); }}
    .banner-fail {{ background: var(--fail-bg); color: var(--fail-fg); border-color: var(--fail-fg); }}
    .banner h1 {{ margin: 0 0 6px 0; font-size: 1.35rem; }}
    .meta {{ font-size: 0.9rem; opacity: 0.9; display: flex; flex-wrap: wrap; gap: 16px; }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px 20px;
      overflow-x: auto;
    }}
    .alert-card {{ border-color: var(--fail-fg); }}
    h2 {{ margin: 0 0 12px 0; font-size: 1.05rem; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 0.92rem; }}
    th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
    th {{ color: var(--muted); font-weight: 600; }}
    td.num, th.num {{ text-align: right; white-space: nowrap; }}
    code {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.86em;
      background: var(--code-bg);
      padding: 2px 5px;
      border-radius: 4px;
    }}
    .badge {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 600;
      letter-spacing: 0.02em;
    }}
    .badge-pass {{ background: var(--pass-bg); color: var(--pass-fg); }}
    .badge-warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
    .badge-fail {{ background: var(--fail-bg); color: var(--fail-fg); }}
  </style>
</head>
<body>
  <main>
    <header class="banner {banner_cls}">
      <h1>{banner_title}</h1>
      <div class="meta">
        <span>Run ID: <code>{run_id}</code></span>
        <span>Started: {started}</span>
        <span>Finished: {finished}</span>
      </div>
    </header>
    {failed_html}
    <section class="card">
      <h2>Upgrade Steps</h2>
      <table>
        <thead>
          <tr>
            <th>Step</th>
            <th>Status</th>
            <th class="num">Exit</th>
            <th class="num">Duration</th>
            <th>Summary</th>
          </tr>
        </thead>
        <tbody>
          {steps_tbody}
        </tbody>
      </table>
    </section>
    <section class="card">
      <h2>Doctor Health Checks</h2>
      <table>
        <thead>
          <tr>
            <th>Check</th>
            <th>Status</th>
            <th>Summary</th>
          </tr>
        </thead>
        <tbody>
          {doctor_tbody}
        </tbody>
      </table>
    </section>
  </main>
</body>
</html>
"""


def write_report_html(status_data: dict[str, Any], output_path: Path) -> Path:
    """Render and atomically write report.html."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".html.tmp")
    tmp_path.write_text(render_report_html(status_data), encoding="utf-8")
    tmp_path.replace(output_path)
    return output_path
