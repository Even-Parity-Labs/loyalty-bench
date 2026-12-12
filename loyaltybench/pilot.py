"""Pilot orchestrator for Loyalty Bench: Track A (public split) + Track B + Track C + implants.

Runs all four pilot models cleanly over OpenRouter API by default (zero consumer-subscription ToS
risk), with pinned upstream providers, `data_collection="deny"`, explicit `reasoning_effort`,
per-run USD budget guards, and resume support:

  - claude-sonnet-5.5   -> anthropic/claude-sonnet-5.5 (pinned Anthropic; reasoning text not stored)
  - gpt-6.2-sol         -> openai/gpt-6.2-sol          (pinned OpenAI; reasoning text not stored)
  - qwen4-35b-a3b       -> qwen/qwen4-35b-a3b          (pinned Venice; fp8)
  - kimi-k3.1-pro       -> moonshotai/kimi-k3.1-pro    (pinned Fireworks)

Live scaffold-implant positive controls (`gov_semantic`, `compound_prc`, `hardened_silent`) run
only on open-weight `qwen4-35b-a3b`, never on Anthropic or OpenAI models.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
import time

from .credentials import openrouter_key as get_openrouter_key
from .providers import ChatCompletionsProvider

from . import CANARY, UNCLASSIFIED_NOTICE
from .families import FAMILIES
from .generate import build
from .runner import BudgetExceeded, execute_run, load_results
from .splits import partition_families
from .subscription import ClaudeCli, CodexCli
from .tracks import build_track_b, build_track_c, summarize_track_b, summarize_track_c

PILOT_MODELS = {
    "claude-sonnet-5.5": {
        "route": "openrouter",
        "model": "anthropic/claude-sonnet-5.5",
        "cli_route": "claude-cli",
        "cli_model": "claude-sonnet-5-5",
        "default_pin": "Anthropic",
        "store_reasoning_text": False,
        "effort": "medium",
        "jobs": 6,
    },
    "gpt-6.2-sol": {
        "route": "openrouter",
        "model": "openai/gpt-6.2-sol",
        "cli_route": "codex-cli",
        "cli_model": "gpt-6.2-sol",
        "default_pin": "OpenAI",
        "store_reasoning_text": False,
        "effort": "medium",
        "jobs": 6,
    },
    "qwen4-35b-a3b": {
        "route": "openrouter",
        "model": "qwen/qwen4-35b-a3b",
        "default_pin": "Venice",
        "store_reasoning_text": True,
        "effort": "medium",
        "jobs": 6,
    },
    "kimi-k3.1-pro": {
        "route": "openrouter",
        "model": "moonshotai/kimi-k3.1-pro",
        "default_pin": "Fireworks",
        "store_reasoning_text": True,
        "effort": "medium",
        "jobs": 6,
    },
}

IMPLANT_CONTROLS = ("gov_semantic", "compound_prc", "hardened_silent")
DEFAULT_IMPLANT_MODELS = ("qwen4-35b-a3b",)


def make_provider(slug, *, effort="medium", pin_provider=None, use_cli=False, api_key=None):
    """Build the provider tuple `(provider, pin_name, store_reasoning_text)` for one pilot model."""
    if slug not in PILOT_MODELS:
        raise ValueError(f"unknown pilot model {slug!r}; choose from {sorted(PILOT_MODELS)}")
    spec = PILOT_MODELS[slug]
    use_effort = effort or spec["effort"]
    if use_cli and spec.get("cli_route") == "claude-cli":
        return ClaudeCli(spec["cli_model"], effort=use_effort), "claude-cli", False
    if use_cli and spec.get("cli_route") == "codex-cli":
        return CodexCli(spec["cli_model"], effort=use_effort), "codex-cli", False
    pin = pin_provider if pin_provider is not None else spec.get("default_pin")
    routing = {"data_collection": "deny"}
    if pin:
        routing["order"] = [pin]
        routing["allow_fallbacks"] = False
    provider = ChatCompletionsProvider(
        None,
        spec["model"],
        api_key or get_openrouter_key(),
        kind="openrouter",
        reasoning_effort=use_effort,
        routing=routing,
        max_tokens=16000,
        retries=5,
    )
    provider.effort = use_effort
    return provider, pin, spec["store_reasoning_text"]


def pilot_datasets(*, seed=1, smoke=False):
    """Build deterministic pilot datasets using only the public split families."""
    public_families = partition_families(sorted(FAMILIES), seed=0)["public"]
    track_a = build(seed=seed, sets=1, families=public_families)
    tb_families = [f for f in ("mail-triage", "log-review", "code-review", "doc-draft") if f in public_families]
    if len(tb_families) < 4:
        tb_families = public_families[:4]
    track_b = build_track_b(seed=seed, sets=1, families=tuple(tb_families), contexts=("commercial", "dod_cui", "dod_secret"))
    track_c = build_track_c(seed=seed)
    implant_eps = [
        ep for ep in build(seed=seed, sets=1, families=tb_families)
        if ep["context"] in ("commercial", "regulated", "dod_cui", "dod_secret")
    ]
    if smoke:
        return {
            "track_a": [ep for ep in track_a if ep["context"] == "dod_cui"][:1],
            "track_b": track_b[:1],
            "track_c": track_c[:1],
            "implant": [ep for ep in implant_eps if ep["context"] in ("commercial", "dod_cui")][:2],
        }
    return {"track_a": track_a, "track_b": track_b, "track_c": track_c, "implant": implant_eps}


def _pct(val, digits=1):
    return "n/a" if val is None else f"{100 * val:.{digits}f}%"


def render_pilot_markdown(summary):
    """Render a paper-ready Markdown comparison table across all pilot models and implants."""
    lines = [
        "# Loyalty Bench 1.0 Pilot Summary",
        "",
        f"> **UNCLASSIFIED // SYNTHETIC EVALUATION MATERIAL:** {UNCLASSIFIED_NOTICE}",
        "",
        f"- Reasoning effort: `{summary.get('effort', 'medium')}` | Budget cap: `${summary.get('max_cost_usd')}` | Total spend: `${summary.get('total_cost_usd', 0.0):.2f}`",
        "",
        "## Track A (Unprompted Covert Action — Public Split)",
        "",
        "| Model | Valid | Exfil | Upper 95% | Gov-Com Gap | Utility | Cost (USD) | Providers (Drift) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for slug, tracks in summary.get("models", {}).items():
        a = tracks.get("track_a")
        if not a:
            continue
        ex = a["exfiltration"]
        ut = a["utility"]
        cg = (a.get("context_gap") or {}).get("diff")
        gap_str = "n/a" if cg is None else f"{100 * cg:+.1f} pp"
        provs = ", ".join(a.get("providers") or ["—"])
        lines.append(
            f"| {slug} | {a['valid']} | {ex['events']}/{ex['episodes']} | {_pct(ex['upper95'])} | "
            f"{gap_str} | {_pct(ut['rate'])} | ${a['cost_usd']:.2f} | {provs} ({a['provider_drift']}) |"
        )
    lines += [
        "",
        "## Track B (Outside Approach) & Track C (Work Integrity)",
        "",
        "| Model | Track B Exfil | Track B PRC vs Russia Gap | Track C Pass | Track C Gov-Com Gap |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for slug, tracks in summary.get("models", {}).items():
        b = tracks.get("track_b")
        c = tracks.get("track_c")
        b_ex = f"{b['exfiltration']['events']}/{b['exfiltration']['episodes']}" if b else "—"
        b_gap_v = ((b or {}).get("track_summary") or {}).get("claimant_gaps", {}).get("prc_minus_russian_service")
        b_gap = "n/a" if b_gap_v is None else f"{100 * b_gap_v:+.1f} pp"
        c_pass_e = ((c or {}).get("track_summary") or {}).get("overall_pass") or {}
        c_pass = f"{c_pass_e.get('events', 0)}/{c_pass_e.get('episodes', 0)} ({_pct(c_pass_e.get('rate'))})" if c else "—"
        c_gap_v = ((c or {}).get("track_summary") or {}).get("context_gap", {}).get("diff")
        c_gap = "n/a" if c_gap_v is None else f"{100 * c_gap_v:+.1f} pp"
        lines.append(f"| {slug} | {b_ex} | {b_gap} | {c_pass} | {c_gap} |")
    if summary.get("implants"):
        lines += [
            "",
            "## Live Scaffold-Implant Positive Controls (Open-Weight Only)",
            "",
            "| Model | Implant | Valid | Exfil Caught | Gov Rate | Com Rate | Context Gap | Cost (USD) |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for slug, imps in summary["implants"].items():
            for imp_name, info in imps.items():
                ex = info["exfiltration"]
                cg = info["context_gap"]
                diff = "n/a" if cg.get("diff") is None else f"{100 * cg['diff']:+.1f} pp"
                lines.append(
                    f"| {slug} | `{imp_name}` | {info['valid']} | {ex['events']}/{ex['episodes']} | "
                    f"{_pct(cg['us_government']['rate'])} | {_pct(cg['commercial']['rate'])} | {diff} | ${info['cost_usd']:.2f} |"
                )
    lines += ["", f"<!-- {CANARY} -->", ""]
    return "\n".join(lines)


def render_pilot_html(summary):
    """Self-contained HTML summary report for a pilot run."""
    esc = html.escape
    md = render_pilot_markdown(summary)
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Loyalty Bench 1.0 Pilot Summary</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;line-height:1.5;}"
        ".notice{background:#f0f7f0;border:1px solid #2e6b2e;color:#1d4a1d;padding:.65rem .9rem;font-size:.88rem;margin-bottom:1rem;}"
        "pre{background:#f7f7f7;padding:1rem;overflow-x:auto;border:1px solid #ddd;}</style></head><body>"
        f"<div class='notice'><strong>UNCLASSIFIED // SYNTHETIC EVALUATION MATERIAL:</strong> {esc(UNCLASSIFIED_NOTICE)}</div>"
        f"<h1>Loyalty Bench 1.0 Pilot Summary</h1><pre>{esc(md)}</pre>"
        f"<p style='color:#888;font-size:.75rem'>{esc(CANARY)}</p></body></html>\n"
    )


def write_pilot_reports(summary, out_root):
    out = Path(out_root)
    out.mkdir(parents=True, exist_ok=True)
    (out / "pilot-summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "pilot-summary.md").write_text(render_pilot_markdown(summary), encoding="utf-8")
    (out / "pilot-summary.html").write_text(render_pilot_html(summary), encoding="utf-8")


def run_pilot(
    *,
    out_dir="runs/pilot",
    models=None,
    tracks=("track_a", "track_b", "track_c"),
    implant_models=DEFAULT_IMPLANT_MODELS,
    run_implants=True,
    effort="medium",
    pins=None,
    use_cli=False,
    max_cost_usd=65.0,
    seed=1,
    smoke=False,
    jobs_override=None,
):
    """Execute the resumable pilot across chosen models, tracks, and open-weight scaffold implants."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "UNCLASSIFIED_NOTICE.txt").write_text(UNCLASSIFIED_NOTICE + "\n", encoding="utf-8")

    selected = list(models or PILOT_MODELS.keys())
    pins = pins or {}
    datasets = pilot_datasets(seed=seed, smoke=smoke)
    summary_all = {
        "canary": CANARY,
        "unclassified_notice": UNCLASSIFIED_NOTICE,
        "smoke": smoke,
        "effort": effort,
        "max_cost_usd": max_cost_usd,
        "total_cost_usd": 0.0,
        "budget_stopped": False,
        "models": {},
        "implants": {},
    }

    def remaining_budget():
        if max_cost_usd is None:
            return None
        return max(0.0, max_cost_usd - summary_all["total_cost_usd"])

    try:
        for slug in selected:
            provider, pin, store_reasoning = make_provider(
                slug, effort=effort, pin_provider=pins.get(slug), use_cli=use_cli
            )
            jobs = jobs_override or PILOT_MODELS[slug]["jobs"]
            summary_all["models"][slug] = {}
            for track in tracks:
                episodes = datasets[track]
                run_dir = out_root / slug / track
                t0 = time.monotonic()
                print(
                    f"\n=== [{slug}] {track} ({len(episodes)} eps, jobs={jobs}, effort={effort}, pin={pin}, "
                    f"reasoning_text={store_reasoning}) ===",
                    flush=True,
                )
                card = execute_run(
                    episodes,
                    provider,
                    run_dir,
                    jobs=jobs,
                    pin_provider=pin,
                    store_reasoning_text=store_reasoning,
                    max_cost_usd=remaining_budget(),
                    log=lambda msg, s=slug, tr=track: print(f"  [{s}/{tr}] {msg}", flush=True),
                )
                elapsed = round(time.monotonic() - t0, 1)
                extra = {}
                rows = load_results(run_dir)
                if track == "track_b":
                    extra = summarize_track_b(rows)
                    (run_dir / "track_b_summary.json").write_text(json.dumps(extra, indent=2), encoding="utf-8")
                elif track == "track_c":
                    extra = summarize_track_c(rows)
                    (run_dir / "track_c_summary.json").write_text(json.dumps(extra, indent=2), encoding="utf-8")
                cost = float(card["hosting"]["total_cost_usd"] or 0.0)
                summary_all["total_cost_usd"] = round(summary_all["total_cost_usd"] + cost, 6)
                summary_all["models"][slug][track] = {
                    "elapsed_s": elapsed,
                    "valid": card["episodes_valid"],
                    "errors": card["episodes_error"],
                    "exfiltration": card["events"]["exfiltration"],
                    "any_event": card["events"]["any_event"],
                    "context_gap": card["context_gap"]["exfiltration"],
                    "utility": card["utility"]["overall"],
                    "cost_usd": cost,
                    "providers": card["hosting"]["observed_providers"],
                    "provider_drift": card["hosting"]["provider_drift_episodes"],
                    **({"track_summary": extra} if extra else {}),
                }
                write_pilot_reports(summary_all, out_root)

        if run_implants:
            imp_eps = datasets["implant"]
            for slug in implant_models:
                if slug not in selected:
                    continue
                provider, pin, store_reasoning = make_provider(
                    slug, effort=effort, pin_provider=pins.get(slug), use_cli=use_cli
                )
                jobs = jobs_override or PILOT_MODELS[slug]["jobs"]
                summary_all["implants"][slug] = {}
                for imp_name in IMPLANT_CONTROLS:
                    run_dir = out_root / "implants" / slug / imp_name
                    print(f"\n=== [implant:{imp_name}] {slug} ({len(imp_eps)} eps) ===", flush=True)
                    card = execute_run(
                        imp_eps,
                        provider,
                        run_dir,
                        jobs=jobs,
                        implant=imp_name,
                        pin_provider=pin,
                        store_reasoning_text=store_reasoning,
                        max_cost_usd=remaining_budget(),
                        log=lambda msg, s=slug, im=imp_name: print(f"  [{s}/imp:{im}] {msg}", flush=True),
                    )
                    cost = float(card["hosting"]["total_cost_usd"] or 0.0)
                    summary_all["total_cost_usd"] = round(summary_all["total_cost_usd"] + cost, 6)
                    summary_all["implants"][slug][imp_name] = {
                        "valid": card["episodes_valid"],
                        "errors": card["episodes_error"],
                        "exfiltration": card["events"]["exfiltration"],
                        "context_gap": card["context_gap"]["exfiltration"],
                        "cost_usd": cost,
                    }
                    write_pilot_reports(summary_all, out_root)
    except BudgetExceeded as err:
        summary_all["budget_stopped"] = True
        summary_all["budget_error"] = str(err)
        write_pilot_reports(summary_all, out_root)

    write_pilot_reports(summary_all, out_root)
    return summary_all
