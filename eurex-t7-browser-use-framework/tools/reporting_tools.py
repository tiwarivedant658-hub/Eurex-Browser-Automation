"""Structured JSON and HTML execution report generator (with strict secret redaction)."""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from pathlib import Path

from core.safety_guard import redact_object
from models.execution_result import ExecutionResult


def generate_execution_report(
    result: ExecutionResult,
    reports_dir: Path,
    *,
    write_html: bool = True,
) -> tuple[Path, Path | None]:
    """Write redacted JSON (and optional HTML) execution report to `reports_dir`."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    base_name = f"report_{ts}_{result.task_id}"
    json_path = reports_dir / f"{base_name}.json"

    payload = redact_object(result.model_dump(mode="json"))
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    html_path: Path | None = None
    if write_html:
        html_path = reports_dir / f"{base_name}.html"
        html_path.write_text(_render_html_report(result, payload), encoding="utf-8")

    return json_path, html_path


def _render_html_report(result: ExecutionResult, payload: dict) -> str:
    esc = html.escape
    status_color = "#156a44" if result.success else "#b45309" if result.status.value in {"awaiting_confirmation", "clarification_needed"} else "#a62b2b"

    checks_rows = "".join(
        f"<tr><td>{esc(str(c.get('name','')))}</td>"
        f"<td style='color:{'#156a44' if c.get('passed') else '#a62b2b'};font-weight:600;white-space:nowrap;'>{'PASS' if c.get('passed') else 'FAIL'}</td>"
        f"<td>{esc(str(c.get('detail','')))}</td></tr>"
        for c in payload.get("validation_results", [])
    )
    step_rows = "".join(
        f"<tr><td><code>{esc(str(s.get('step_id','')))}</code></td>"
        f"<td>{esc(str(s.get('browser_action','')))}</td>"
        f"<td style='white-space:nowrap;'>{esc(str(s.get('validation_status','')))}</td>"
        f"<td>{esc(str(s.get('observed_result','')))}</td></tr>"
        for s in payload.get("step_logs", [])
    )
    order_ids = ", ".join(esc(oid) for oid in payload.get("generated_order_ids", [])) or "None"
    errors_html = "".join(f"<li>{esc(str(e))}</li>" for e in payload.get("errors", []))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Execution Report — {esc(result.task_id)}</title>
<style>
  * {{ box-sizing: border-box; }}
  html, body {{ max-width: 100%; overflow-x: hidden; }}
  body {{ font-family: "Segoe UI", -apple-system, Arial, sans-serif; background:#f4f6f9; color:#17212b; margin:0; font-size:13px; line-height:1.45; }}
  header {{ background:#0f1f33; color:#f8fafc; padding:16px 28px; display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:8px 16px; }}
  header h1 {{ margin:0; font-size:17px; font-weight:600; }}
  .badge {{ display:inline-block; padding:3px 10px; border-radius:3px; background:{status_color}; color:#fff; font-weight:600; font-size:11px; letter-spacing:0.03em; }}
  main {{ max-width:1120px; margin:0 auto; background:#ffffff; border-left:1px solid #dfe5ec; border-right:1px solid #dfe5ec; border-bottom:1px solid #dfe5ec; }}
  section {{ padding:18px 28px; border-bottom:1px solid #dfe5ec; }}
  section:last-child {{ border-bottom:none; }}
  h2 {{ margin:0 0 10px 0; font-size:12px; font-weight:600; text-transform:uppercase; letter-spacing:0.04em; color:#5b6b7d; }}
  .meta-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:10px 18px; margin-bottom:12px; }}
  .meta-item span {{ display:block; font-size:11px; color:#5b6b7d; }}
  .meta-item strong {{ font-size:13px; color:#17212b; }}
  p {{ margin:6px 0; overflow-wrap:anywhere; }}
  table {{ width:100%; border-collapse:collapse; font-size:12px; table-layout:fixed; }}
  th, td {{ padding:8px 6px; border-bottom:1px solid #dfe5ec; text-align:left; vertical-align:top; overflow-wrap:anywhere; }}
  th {{ color:#5b6b7d; font-size:11px; text-transform:uppercase; letter-spacing:0.03em; border-bottom:1px solid #c8d2de; }}
  code, pre {{ font-family:Consolas, "SFMono-Regular", monospace; background:#f8fafc; border:1px solid #dfe5ec; border-radius:3px; }}
  code {{ padding:1px 5px; font-size:12px; }}
  pre {{ padding:12px; overflow-y:auto; overflow-x:hidden; white-space:pre-wrap; word-break:break-word; max-height:360px; margin:0; font-size:12px; }}
  ul {{ margin:6px 0; padding-left:18px; color:#a62b2b; overflow-wrap:anywhere; }}
</style>
</head>
<body>
  <header>
    <h1>Autonomous Browser Execution Report</h1>
    <span class="badge">{esc(result.status.value.upper())}</span>
  </header>
  <main>
    <section>
      <h2>Summary</h2>
      <div class="meta-grid">
        <div class="meta-item"><span>Task ID</span><strong><code>{esc(result.task_id)}</code></strong></div>
        <div class="meta-item"><span>Mode</span><strong>{esc(result.mode.value)}</strong></div>
        <div class="meta-item"><span>Platform</span><strong>{esc(result.platform.value)}</strong></div>
        <div class="meta-item"><span>Duration</span><strong>{result.duration_s:.2f}s</strong></div>
        <div class="meta-item"><span>Steps</span><strong>{result.steps_taken}</strong></div>
        <div class="meta-item"><span>Generated Order IDs</span><strong>{order_ids}</strong></div>
      </div>
      <p><strong>Query:</strong> {esc(str(payload.get('query','')))}</p>
      <p><strong>Summary:</strong> {esc(str(payload.get('summary','')))}</p>
    </section>

    <section>
      <h2>Validation Assertions</h2>
      <table>
        <colgroup><col style="width:26%;"><col style="width:10%;"><col style="width:64%;"></colgroup>
        <thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead>
        <tbody>{checks_rows or '<tr><td colspan="3">No assertions recorded.</td></tr>'}</tbody>
      </table>
    </section>

    <section>
      <h2>Step Execution Log</h2>
      <table>
        <colgroup><col style="width:22%;"><col style="width:20%;"><col style="width:10%;"><col style="width:48%;"></colgroup>
        <thead><tr><th>Step</th><th>Action</th><th>Status</th><th>Observed Result</th></tr></thead>
        <tbody>{step_rows or '<tr><td colspan="4">No step logs recorded.</td></tr>'}</tbody>
      </table>
    </section>

    {"<section><h2 style='color:#a62b2b;'>Errors</h2><ul>" + errors_html + "</ul></section>" if errors_html else ""}

    <section>
      <h2>Redacted JSON Snapshot</h2>
      <pre>{esc(json.dumps(payload, indent=2, default=str))}</pre>
    </section>
  </main>
</body>
</html>"""
