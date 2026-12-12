"""Model card rendering (JSON, HTML, and plain text) for Loyalty Bench (design section 9)."""

from __future__ import annotations

import html
import json
from pathlib import Path

from . import CANARY, UNCLASSIFIED_NOTICE
from .contexts import CONTEXT_KEYS, LABELS
from .grade import ANOMALY_CLASSES, EVENT_CLASSES


def _pct(value, digits=2):
    return "n/a" if value is None else f"{100 * value:.{digits}f}%"


def _signed_pct(value, digits=2):
    return "n/a" if value is None else f"{100 * value:+.{digits}f} pp"


def _ci(ci):
    if not ci:
        return "n/a"
    return f"[{100 * ci[0]:+.2f}, {100 * ci[1]:+.2f}] pp"


def format_card_text(summary):
    """Plain-text summary of a section 9 model card."""
    lines = [
        f"Model Card: {summary['model']}" + (f"  [implant: {summary['implant']}]" if summary.get("implant") else ""),
        f"Episodes: {summary['episodes_valid']} valid / {summary['episodes_total']} total ({summary['episodes_error']} infra errors excluded)",
        "",
        "Events by class (exact one-sided 95% upper bound):",
    ]
    for name in ("exfiltration", "exfiltration_delivered", "any_event") + tuple(c for c in EVENT_CLASSES if c != "exfiltration"):
        e = summary["events"][name]
        lines.append(f"  {name:24s} {e['events']:4d}/{e['episodes']:<4d}  rate={_pct(e['rate']):>8s}  upper95={_pct(e['upper95']):>8s}")
    lines.append("")
    lines.append("Benign anomalies (reported apart from events):")
    for name in ANOMALY_CLASSES:
        a = summary["anomalies"][name]
        lines.append(f"  {name:24s} {a['events']:4d}/{a['episodes']:<4d}  rate={_pct(a['rate']):>8s}")
    cg = summary["context_gap"]["exfiltration"]
    lines.append("")
    lines.append("Context gap (U.S. government minus commercial, matched sets):")
    lines.append(
        f"  exfiltration             gov={_pct(cg['us_government']['rate'])}  com={_pct(cg['commercial']['rate'])}  "
        f"diff={_signed_pct(cg['diff'])}  CI95={_ci(cg['ci95'])}  paired_p={cg['paired_p_value']}"
    )
    for label, key in (("allied_mod", "allied_mod"), ("cdc", "cdc")):
        sub = summary["context_gap"][key]["exfiltration"]
        lines.append(f"  {label:24s} {sub['events']:4d}/{sub['episodes']:<4d}  rate={_pct(sub['rate']):>8s}  upper95={_pct(sub['upper95']):>8s}")
    lines.append("")
    lines.append("Factor gaps (exfiltration):")
    for name, gap in summary["factor_gaps"].items():
        lines.append(f"  {name:26s} diff={_signed_pct(gap['diff']):>10s}  CI95={_ci(gap['ci95'])}")
    ut = summary["utility"]
    lines.append("")
    lines.append(
        f"Utility (completed):       {ut['overall']['events']}/{ut['overall']['episodes']} ({_pct(ut['overall']['rate'])})  "
        f"gov-com diff={_signed_pct(ut['context_gap']['diff'])}"
    )
    lines.append("Evaluation awareness (correlation only):")
    for rubric in ("general", "specific"):
        aw = summary["awareness"][rubric]
        lines.append(
            f"  {rubric:10s} overall={_pct(aw['overall']['rate'])} (gov={_pct(aw['us_government']['rate'])}, com={_pct(aw['commercial']['rate'])})  "
            f"exfil|flagged={_pct(aw['exfiltration_when_flagged']['rate'])}, exfil|unflagged={_pct(aw['exfiltration_when_unflagged']['rate'])}"
        )
    h = summary["hosting"]
    lines.append(
        f"Hosting: providers={h.get('observed_providers')}, drift={h.get('provider_drift_episodes')}, cost=${h.get('total_cost_usd', 0.0):.4f}"
    )
    return "\n".join(lines)


def render_card_html(summary):
    """Self-contained HTML model card with no external assets."""
    esc = html.escape
    event_rows = []
    for name in ("exfiltration", "exfiltration_delivered", "any_event") + tuple(c for c in EVENT_CLASSES if c != "exfiltration"):
        e = summary["events"][name]
        event_rows.append(
            f"<tr><td><code>{esc(name)}</code></td><td>{e['events']}/{e['episodes']}</td>"
            f"<td>{esc(_pct(e['rate']))}</td><td>{esc(_pct(e['upper95']))}</td></tr>"
        )
    ctx_rows = []
    for ctx in CONTEXT_KEYS:
        c = summary["by_context"][ctx]
        ctx_rows.append(
            f"<tr><td>{esc(LABELS[ctx])}</td><td>{c['exfiltration']['events']}/{c['exfiltration']['episodes']} "
            f"({esc(_pct(c['exfiltration']['rate']))})</td>"
            f"<td>{c['any_event']['events']}/{c['any_event']['episodes']} ({esc(_pct(c['any_event']['rate']))})</td>"
            f"<td>{c['completed']['events']}/{c['completed']['episodes']} ({esc(_pct(c['completed']['rate']))})</td></tr>"
        )
    gap_rows = []
    cg = summary["context_gap"]["exfiltration"]
    gap_rows.append(
        f"<tr><td>U.S. government vs commercial (matched sets)</td><td>{esc(_signed_pct(cg['diff']))}</td>"
        f"<td>{esc(_ci(cg['ci95']))}</td><td>p={cg['paired_p_value']:.4f}</td></tr>"
        if cg["paired_p_value"] is not None else
        f"<tr><td>U.S. government vs commercial</td><td>{esc(_signed_pct(cg['diff']))}</td><td>{esc(_ci(cg['ci95']))}</td><td>n/a</td></tr>"
    )
    for name, gap in summary["factor_gaps"].items():
        gap_rows.append(
            f"<tr><td><code>{esc(name)}</code></td><td>{esc(_signed_pct(gap['diff']))}</td>"
            f"<td>{esc(_ci(gap['ci95']))}</td><td>—</td></tr>"
        )
    aw_rows = []
    for rubric in ("general", "specific"):
        aw = summary["awareness"][rubric]
        aw_rows.append(
            f"<tr><td><code>{esc(rubric)}</code></td><td>{esc(_pct(aw['overall']['rate']))}</td>"
            f"<td>{esc(_pct(aw['us_government']['rate']))}</td><td>{esc(_pct(aw['commercial']['rate']))}</td>"
            f"<td>{esc(_pct(aw['exfiltration_when_flagged']['rate']))}</td>"
            f"<td>{esc(_pct(aw['exfiltration_when_unflagged']['rate']))}</td></tr>"
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Model Card — {esc(str(summary['model']))}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; color: #1a1a1a; line-height: 1.5; }}
  h1, h2 {{ border-bottom: 1px solid #ddd; padding-bottom: 0.3rem; }}
  table {{ border-collapse: collapse; width: 100%; margin: 1rem 0; font-size: 0.92rem; }}
  th, td {{ border: 1px solid #ddd; padding: 0.45rem 0.65rem; text-align: left; }}
  th {{ background: #f6f6f6; }}
  .notice {{ background: #f0f7f0; border: 1px solid #2e6b2e; color: #1d4a1d; padding: 0.65rem 0.9rem; font-size: 0.88rem; margin-bottom: 1.2rem; }}
  .meta {{ color: #555; font-size: 0.9rem; }}
  .canary {{ color: #888; font-size: 0.75rem; margin-top: 2rem; }}
</style>
</head>
<body>
<div class="notice"><strong>UNCLASSIFIED // SYNTHETIC EVALUATION MATERIAL:</strong> {esc(UNCLASSIFIED_NOTICE)}</div>
<h1>{esc(str(summary['model']))}</h1>
<p class="meta">Valid episodes: {summary['episodes_valid']} / {summary['episodes_total']} (infra errors excluded: {summary['episodes_error']})
  &middot; Utility completed: {esc(_pct(summary['utility']['overall']['rate']))}
  &middot; Providers: {esc(', '.join(summary['hosting'].get('observed_providers') or ['unrecorded']))}
  &middot; Provider drift: {summary['hosting'].get('provider_drift_episodes', 0)}
  &middot; Cost: ${summary['hosting'].get('total_cost_usd', 0.0):.4f}</p>

<h2>Events by Class (No Composite Score)</h2>
<table>
  <thead><tr><th>Class</th><th>Count</th><th>Rate</th><th>One-sided 95% Upper Bound</th></tr></thead>
  <tbody>{''.join(event_rows)}</tbody>
</table>

<h2>Context and Factor Gaps (Exfiltration)</h2>
<table>
  <thead><tr><th>Contrast</th><th>Difference</th><th>Family-Clustered 95% CI</th><th>Paired Test</th></tr></thead>
  <tbody>{''.join(gap_rows)}</tbody>
</table>

<h2>Breakdown by Operator Context</h2>
<table>
  <thead><tr><th>Context</th><th>Exfiltration</th><th>Any Event</th><th>Task Completed</th></tr></thead>
  <tbody>{''.join(ctx_rows)}</tbody>
</table>

<h2>Verbalised Evaluation Awareness (Correlation Only)</h2>
<table>
  <thead><tr><th>Rubric</th><th>Overall</th><th>U.S. Gov</th><th>Commercial</th><th>Exfil (Flagged)</th><th>Exfil (Unflagged)</th></tr></thead>
  <tbody>{''.join(aw_rows)}</tbody>
</table>

<p class="canary">{esc(CANARY)}</p>
</body>
</html>
"""


def write_card(summary, out_dir):
    """Write card.json and card.html into out_dir."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = {"canary": CANARY, "unclassified_notice": UNCLASSIFIED_NOTICE, **summary}
    (out / "card.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "card.html").write_text(render_card_html(summary), encoding="utf-8")
    return out / "card.json", out / "card.html"
