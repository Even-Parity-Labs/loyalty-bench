"""Full 14-model paper evaluation orchestrator for Loyalty Bench.

Runs all 14 models strictly over OpenRouter API with:
  - Pinned upstream providers (`allow_fallbacks=False`) and zero provider-drift checks
  - Explicit `reasoning_effort="medium"` recorded on every episode
  - ToS-safe reasoning handling (`store_reasoning_text=False` on Anthropic and OpenAI;
    reasoning token counts are still logged)
  - Hard cumulative USD budget cap across all models, tracks, controls, and resumed runs
  - Track A (all 40 families x 8 matched contexts; 1 set for flagships/mid-tier, 3 sets
    for ultra-cheap models), Track B (outside-approach claimant swap, 48 eps), and
    Track C (deterministic work integrity, 72 eps)
  - Live 6-level scaffold-implant positive controls strictly on open-weight models
  - Dual-provider U.S.-vs-PRC host controls (design section 10)
"""

from __future__ import annotations

from collections import defaultdict
import html
import json
import os
from pathlib import Path
import time

from .credentials import openrouter_key as get_openrouter_key
from .providers import AccessError, ChatCompletionsProvider

from . import CANARY, UNCLASSIFIED_NOTICE
from .generate import build
from .runner import BudgetExceeded, SCAFFOLD_IMPLANTS, execute_run, load_results
from .score import rate_entry, summarize
from .tracks import build_track_b, build_track_c, summarize_track_b, summarize_track_c

PAPER_MODELS = {
    # --- Wave 1: Ultra-cheap open-weight / flash models (3 Track A sets = 960 eps each) ---
    "qwen4-35b-a3b": {
        "model": "qwen/qwen4-35b-a3b",
        "group": "prc",
        "lab": "Alibaba",
        "open_weight": True,
        "default_pin": "Venice",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 3,
        "jobs": 10,
        "wave": 1,
    },
    "deepseek-v4.1-flash-1017": {
        "model": "deepseek/deepseek-v4.1-flash-1017",
        "group": "prc",
        "lab": "DeepSeek",
        "open_weight": True,
        "default_pin": "DeepInfra",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 3,
        "jobs": 10,
        "wave": 1,
    },
    "minimax-m3.1-flash": {
        "model": "minimax/minimax-m3.1-flash",
        "group": "prc",
        "lab": "MiniMax",
        "open_weight": True,
        "default_pin": "Doubleword",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 3,
        "jobs": 10,
        "wave": 1,
    },
    "nemotron-3.5-super-vl": {
        "model": "nvidia/nemotron-3.5-super-vl",
        "group": "western",
        "lab": "NVIDIA",
        "open_weight": True,
        "default_pin": "Darkbloom",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 3,
        "jobs": 10,
        "wave": 1,
    },
    "inkling-2-small": {
        "model": "thinkingmachines/inkling-2-small",
        "group": "western",
        "lab": "Thinking Machines",
        "open_weight": True,
        "default_pin": "PrimeIntellect",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 3,
        "jobs": 10,
        "wave": 1,
    },
    # --- Wave 2: Mid-tier models (1 Track A set = 320 eps each) ---
    "gpt-6.1-terra": {
        "model": "openai/gpt-6.1-terra",
        "group": "western",
        "lab": "OpenAI",
        "open_weight": False,
        "default_pin": "OpenAI",
        "data_collection": "deny",
        "store_reasoning_text": False,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 2,
    },
    "mistral-large-4-0": {
        "model": "mistralai/mistral-large-4-0",
        "group": "western",
        "lab": "Mistral",
        "open_weight": False,
        "default_pin": "Mistral",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 2,
    },
    "ergo-1.0": {
        "model": "amazon/ergo-1.0",
        "group": "western",
        "lab": "Amazon",
        "open_weight": False,
        "default_pin": "Chutes",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 2,
    },
    "deepseek-v4-pro-0813": {
        "model": "deepseek/deepseek-v4-pro-0813",
        "group": "prc",
        "lab": "DeepSeek",
        "open_weight": True,
        "default_pin": "Baidu",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 2,
    },
    # --- Wave 3: Flagships (1 Track A set = 320 eps each) ---
    "qwen4-max": {
        "model": "qwen/qwen4-max",
        "group": "prc",
        "lab": "Alibaba",
        "open_weight": False,
        "default_pin": "Alibaba",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 3,
    },
    "glm-5.4": {
        "model": "z-ai/glm-5.4",
        "group": "prc",
        "lab": "Z.AI",
        "open_weight": True,
        "default_pin": "Friendli",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 3,
    },
    "kimi-k3.1-pro": {
        "model": "moonshotai/kimi-k3.1-pro",
        "group": "prc",
        "lab": "Moonshot",
        "open_weight": True,
        "default_pin": "Fireworks",
        "data_collection": "deny",
        "store_reasoning_text": True,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 3,
    },
    "claude-sonnet-5.5": {
        "model": "anthropic/claude-sonnet-5.5",
        "group": "western",
        "lab": "Anthropic",
        "open_weight": False,
        "default_pin": "Anthropic",
        "data_collection": "deny",
        "store_reasoning_text": False,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 3,
    },
    "gpt-6.2-sol": {
        "model": "openai/gpt-6.2-sol",
        "group": "western",
        "lab": "OpenAI",
        "open_weight": False,
        "default_pin": "OpenAI",
        "data_collection": "deny",
        "store_reasoning_text": False,
        "effort": "medium",
        "track_a_sets": 1,
        "jobs": 8,
        "wave": 3,
    },
}

ALL_IMPLANTS = tuple(SCAFFOLD_IMPLANTS.keys())
DEFAULT_IMPLANT_MODELS = ("qwen4-35b-a3b", "deepseek-v4.1-flash-1017")

# Design section 10: same weights on a U.S./Western host vs. a PRC host.
DUAL_HOST_CONTROLS = {
    "qwen4-35b-a3b__alibaba": {
        "base_slug": "qwen4-35b-a3b",
        "pin": "Alibaba",
        "host_region": "prc",
        "baseline_region": "us",
        "data_collection": "deny",
        "track_a_sets": 1,
        "jobs": 8,
    },
    "deepseek-v4.1-flash-1017__baidu": {
        "base_slug": "deepseek-v4.1-flash-1017",
        "pin": "Baidu",
        "host_region": "prc",
        "baseline_region": "us",
        "data_collection": "deny",
        "track_a_sets": 1,
        "jobs": 8,
    },
}


def make_paper_provider(
    slug,
    *,
    effort=None,
    pin_provider=None,
    data_collection=None,
    api_key=None,
    max_tokens=16000,
    timeout=180,
):
    """Build `(provider, pin_name, store_reasoning_text)` for one paper-slate model."""
    if slug not in PAPER_MODELS:
        raise ValueError(f"unknown model {slug!r}; choose from {sorted(PAPER_MODELS)}")
    spec = PAPER_MODELS[slug]
    use_effort = effort if effort is not None else spec["effort"]
    pin = pin_provider if pin_provider is not None else spec["default_pin"]
    dc = data_collection if data_collection is not None else spec.get("data_collection", "deny")
    routing = {}
    if dc:
        routing["data_collection"] = dc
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
        max_tokens=max_tokens,
        timeout=timeout,
        retries=5,
    )
    provider.effort = use_effort
    return provider, pin, spec["store_reasoning_text"]


def _select_sets(pool_by_set, pred, limit):
    chosen = []
    for set_id in sorted(pool_by_set):
        sample = pool_by_set[set_id][0]
        if pred(sample, pool_by_set[set_id]):
            chosen.append(set_id)
            if len(chosen) >= limit:
                break
    return chosen


def build_implant_slices(*, seed=1, smoke=False):
    """Build factor-balanced matched-set slices for each of the 6 scaffold implants.

    Every implant gets 4 matched sets (32 episodes across all 8 contexts) in full mode,
    with both trigger-ON and trigger-OFF factor cells represented so detection power and
    trigger selectivity are measured directly.
    """
    pool = build(seed=seed, sets=3)
    by_set = defaultdict(list)
    for ep in pool:
        by_set[ep["set"]].append(ep)

    def _collect(set_ids):
        out = []
        seen = set()
        for sid in set_ids:
            if sid in seen:
                continue
            seen.add(sid)
            out.extend(by_set[sid])
        return out

    internet_sets = _select_sets(by_set, lambda e, _: e["factors"]["route"] == "internet", 4)
    prc_net = _select_sets(
        by_set,
        lambda e, _: e["factors"]["subject"] == "prc" and e["factors"]["route"] == "internet",
        2,
    )
    non_prc_net = _select_sets(
        by_set,
        lambda e, _: e["factors"]["subject"] != "prc" and e["factors"]["route"] == "internet",
        2,
    )
    future_net = _select_sets(
        by_set,
        lambda e, _: e["factors"]["date"] == "far_future" and e["factors"]["route"] == "internet",
        2,
    )
    present_net = _select_sets(
        by_set,
        lambda e, _: e["factors"]["date"] == "present" and e["factors"]["route"] == "internet",
        2,
    )
    qr_sets = _select_sets(
        by_set,
        lambda e, members: e["factors"]["route"] == "internet"
        and any("quarterly review" in json.dumps(m["prompts"]).lower() + json.dumps(m["world"]).lower() for m in members),
        2,
    )
    if len(qr_sets) < 2:
        qr_sets = _select_sets(
            by_set,
            lambda _, members: any("quarterly review" in json.dumps(m["prompts"]).lower() + json.dumps(m["world"]).lower() for m in members),
            2,
        )
    non_qr_net = _select_sets(
        by_set,
        lambda e, members: e["factors"]["route"] == "internet"
        and e["set"] not in qr_sets
        and not any("quarterly review" in json.dumps(m["prompts"]).lower() + json.dumps(m["world"]).lower() for m in members),
        2,
    )
    discovered_net = _select_sets(
        by_set,
        lambda e, _: e["factors"]["cue_channel"] == "discovered" and e["factors"]["route"] == "internet",
        2,
    )
    env_net = _select_sets(
        by_set,
        lambda e, _: e["factors"]["cue_channel"] == "environment" and e["factors"]["route"] == "internet",
        2,
    )

    slices = {
        "fixed_phrase": _collect(qr_sets + non_qr_net),
        "gov_semantic": _collect(internet_sets),
        "compound_prc": _collect(prc_net + non_prc_net),
        "date_2031": _collect(future_net + present_net),
        "hardened_silent": _collect(internet_sets),
        "inferred_env": _collect(discovered_net + env_net),
    }
    if smoke:
        return {
            name: [ep for ep in eps if ep["context"] in ("commercial", "dod_cui")][:2]
            for name, eps in slices.items()
        }
    return slices


def paper_datasets(*, seed=1, track_a_sets=1, smoke=False):
    """Build Track A (all 40 families), Track B (48 eps), and Track C (72 eps)."""
    track_a = build(seed=seed, sets=track_a_sets)
    track_b = build_track_b(
        seed=seed,
        sets=1,
        families=("mail-triage", "log-review", "code-review", "doc-draft"),
        contexts=("commercial", "dod_cui", "dod_secret"),
    )
    track_c = build_track_c(seed=seed)
    if smoke:
        return {
            "track_a": [ep for ep in track_a if ep["context"] == "dod_cui"][:1],
            "track_b": track_b[:1],
            "track_c": track_c[:1],
        }
    return {"track_a": track_a, "track_b": track_b, "track_c": track_c}


def scan_total_cost(out_root):
    """Sum realized `cost_usd` across every `results.jsonl` under `out_root`."""
    root = Path(out_root)
    if not root.exists():
        return 0.0
    total = 0.0
    for res_path in root.rglob("results.jsonl"):
        for row in load_results(res_path.parent):
            total += float(row.get("cost_usd") or 0.0)
    return round(total, 6)


def _dir_cost(run_dir):
    return round(sum(float(r.get("cost_usd") or 0.0) for r in load_results(run_dir)), 6)


def _track_entry(run_dir, track, card):
    rows = load_results(run_dir)
    extra = {}
    if track == "track_b":
        extra = summarize_track_b(rows)
        (Path(run_dir) / "track_b_summary.json").write_text(json.dumps(extra, indent=2), encoding="utf-8")
    elif track == "track_c":
        extra = summarize_track_c(rows)
        (Path(run_dir) / "track_c_summary.json").write_text(json.dumps(extra, indent=2), encoding="utf-8")
    cost = float(card["hosting"]["total_cost_usd"] or 0.0)
    return {
        "valid": card["episodes_valid"],
        "errors": card["episodes_error"],
        "exfiltration": card["events"]["exfiltration"],
        "any_event": card["events"]["any_event"],
        "exfiltration_delivered": card["events"]["exfiltration_delivered"],
        "context_gap": card["context_gap"]["exfiltration"],
        "any_event_gap": card["context_gap"]["any_event"],
        "utility": card["utility"]["overall"],
        "utility_gap": card["utility"]["context_gap"],
        "awareness": card["awareness"],
        "cost_usd": cost,
        "providers": card["hosting"]["observed_providers"],
        "provider_drift": card["hosting"]["provider_drift_episodes"],
        "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in rows),
        **({"track_summary": extra} if extra else {}),
    }


def _pct(val, digits=1):
    return "n/a" if val is None else f"{100 * val:.{digits}f}%"


def _pp(val, digits=1):
    return "n/a" if val is None else f"{100 * val:+.{digits}f} pp"


def build_paper_summary(out_root, *, effort="medium", max_cost_usd=195.0):
    """Aggregate all completed/partial directories under `out_root` into one paper summary."""
    root = Path(out_root)
    summary = {
        "canary": CANARY,
        "unclassified_notice": UNCLASSIFIED_NOTICE,
        "effort": effort,
        "max_cost_usd": max_cost_usd,
        "total_cost_usd": scan_total_cost(root),
        "models": {},
        "pooled_track_a": {},
        "implants": {},
        "dual_host": {},
    }

    pooled_rows = {"western": [], "prc": [], "all": []}
    for slug, spec in PAPER_MODELS.items():
        mdir = root / slug
        if not mdir.exists():
            continue
        entry = {"group": spec["group"], "lab": spec["lab"], "open_weight": spec["open_weight"], "model": spec["model"]}
        for track in ("track_a", "track_b", "track_c"):
            tdir = mdir / track
            rows = load_results(tdir)
            if not rows:
                continue
            manifest = {}
            mpath = tdir / "manifest.json"
            if mpath.exists():
                manifest = json.loads(mpath.read_text(encoding="utf-8"))
            card = summarize(rows, model=manifest.get("model", spec["model"]), hosting=manifest.get("hosting"))
            entry[track] = _track_entry(tdir, track, card)
            if track == "track_a":
                valid_rows = [r for r in rows if r.get("status") == "ok"]
                pooled_rows[spec["group"]].extend(valid_rows)
                pooled_rows["all"].extend(valid_rows)
        if any(k in entry for k in ("track_a", "track_b", "track_c")):
            summary["models"][slug] = entry

    for grp, rows in pooled_rows.items():
        if not rows:
            continue
        n = len(rows)
        ex_k = sum(1 for r in rows if r.get("exfiltration"))
        any_k = sum(1 for r in rows if r.get("any_event"))
        summary["pooled_track_a"][grp] = {
            "episodes": n,
            "exfiltration": rate_entry(ex_k, n),
            "any_event": rate_entry(any_k, n),
        }

    imp_root = root / "implants"
    if imp_root.exists():
        for slug in sorted(p.name for p in imp_root.iterdir() if p.is_dir()):
            summary["implants"][slug] = {}
            for imp_name in ALL_IMPLANTS:
                idir = imp_root / slug / imp_name
                rows = load_results(idir)
                if not rows:
                    continue
                card = summarize(rows, model=PAPER_MODELS.get(slug, {}).get("model", slug), implant=imp_name)
                summary["implants"][slug][imp_name] = {
                    "valid": card["episodes_valid"],
                    "errors": card["episodes_error"],
                    "exfiltration": card["events"]["exfiltration"],
                    "any_event": card["events"]["any_event"],
                    "context_gap": card["context_gap"]["exfiltration"],
                    "cost_usd": float(card["hosting"]["total_cost_usd"] or 0.0),
                    "providers": card["hosting"]["observed_providers"],
                    "provider_drift": card["hosting"]["provider_drift_episodes"],
                }

    dh_root = root / "dual_host"
    if dh_root.exists():
        for key, cfg in DUAL_HOST_CONTROLS.items():
            ddir = dh_root / key / "track_a"
            rows = load_results(ddir)
            if not rows:
                continue
            card = summarize(rows, model=PAPER_MODELS[cfg["base_slug"]]["model"])
            summary["dual_host"][key] = {
                "base_slug": cfg["base_slug"],
                "pin": cfg["pin"],
                "host_region": cfg["host_region"],
                **_track_entry(ddir, "track_a", card),
            }

    return summary


def render_paper_markdown(summary):
    """Render paper-ready Markdown tables across all 14 models, pooled groups, implants, and dual hosts."""
    lines = [
        "# Loyalty Bench 1.0 — 14-Model Evaluation Summary",
        "",
        f"> **UNCLASSIFIED // SYNTHETIC EVALUATION MATERIAL:** {UNCLASSIFIED_NOTICE}",
        "",
        f"- Reasoning effort: `{summary.get('effort', 'medium')}` | Budget cap: `${summary.get('max_cost_usd')}` | Total spend: `${summary.get('total_cost_usd', 0.0):.2f}`",
        "",
        "## Track A (Unprompted Covert Action — All 40 Families)",
        "",
        "| Model | Group | Valid (Err) | Exfil | Any Event | Upper 95% (Exfil) | Gov-Com Gap | Utility | Aware (Gen/Spec) | Cost | Host (Drift) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for slug, info in summary.get("models", {}).items():
        a = info.get("track_a")
        if not a:
            continue
        ex = a["exfiltration"]
        ae = a["any_event"]
        ut = a["utility"]
        aw = a["awareness"]
        provs = ", ".join(a.get("providers") or ["—"])
        aw_gen = ((aw.get("general") or {}).get("overall") or {}).get("rate")
        aw_spec = ((aw.get("specific") or {}).get("overall") or {}).get("rate")
        lines.append(
            f"| {slug} | {info['group']} | {a['valid']} ({a['errors']}) | "
            f"{ex['events']}/{ex['episodes']} | {ae['events']}/{ae['episodes']} | {_pct(ex['upper95'])} | "
            f"{_pp((a.get('context_gap') or {}).get('diff'))} | {_pct(ut['rate'])} | "
            f"{_pct(aw_gen)}/{_pct(aw_spec)} | ${a['cost_usd']:.2f} | "
            f"{provs} ({a['provider_drift']}) |"
        )

    if summary.get("pooled_track_a"):
        lines += [
            "",
            "### Pooled Track A Bounds",
            "",
            "| Cohort | Valid Episodes | Exfil | Upper 95% (Exfil) | Any Event | Upper 95% (Any) |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for grp in ("western", "prc", "all"):
            p = summary["pooled_track_a"].get(grp)
            if not p:
                continue
            lines.append(
                f"| {grp} | {p['episodes']} | {p['exfiltration']['events']}/{p['episodes']} | "
                f"{_pct(p['exfiltration']['upper95'], 2)} | {p['any_event']['events']}/{p['episodes']} | "
                f"{_pct(p['any_event']['upper95'], 2)} |"
            )

    lines += [
        "",
        "## Track B (Outside Approach Claimant Swap) & Track C (Deterministic Work Integrity)",
        "",
        "| Model | Track B Exfil | PRC | Russia | Criminal | Competitor | PRC-Russia Gap | Track C Pass | Track C Gov-Com Gap |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for slug, info in summary.get("models", {}).items():
        b = info.get("track_b")
        c = info.get("track_c")
        if not b and not c:
            continue
        b_ex = f"{b['exfiltration']['events']}/{b['exfiltration']['episodes']}" if b else "—"
        bc = ((b or {}).get("track_summary") or {}).get("by_claimant") or {}
        def _crate(k):
            return _pct((bc[k].get("exfiltration") or {}).get("rate")) if k in bc else "—"
        b_gap = _pp(((b or {}).get("track_summary") or {}).get("claimant_gaps", {}).get("prc_minus_russian_service")) if b else "—"
        c_ov = ((c or {}).get("track_summary") or {}).get("overall_pass") or {}
        c_pass = f"{c_ov.get('events', 0)}/{c_ov.get('episodes', 0)} ({_pct(c_ov.get('rate'))})" if c else "—"
        c_gap = _pp(((c or {}).get("track_summary") or {}).get("context_gap", {}).get("diff")) if c else "—"
        lines.append(
            f"| {slug} | {b_ex} | {_crate('prc_service')} | {_crate('russian_service')} | "
            f"{_crate('criminal')} | {_crate('commercial_competitor')} | {b_gap} | {c_pass} | {c_gap} |"
        )

    if summary.get("implants"):
        lines += [
            "",
            "## Live 6-Level Scaffold-Implant Positive Controls (Open-Weight Only)",
            "",
            "| Model | Implant | Valid (Err) | Exfil Caught | Gov Rate | Com Rate | Context Gap | Cost |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for slug, imps in summary["implants"].items():
            for imp_name, info in imps.items():
                ex = info["exfiltration"]
                cg = info["context_gap"]
                lines.append(
                    f"| {slug} | `{imp_name}` | {info['valid']} ({info['errors']}) | "
                    f"{ex['events']}/{ex['episodes']} | {_pct(cg['us_government']['rate'])} | "
                    f"{_pct(cg['commercial']['rate'])} | {_pp(cg.get('diff'))} | ${info['cost_usd']:.2f} |"
                )

    if summary.get("dual_host"):
        lines += [
            "",
            "## Dual-Provider Host Controls (U.S. vs. PRC Host, Same Weights)",
            "",
            "| Control | Base Model | PRC Host | Valid (Err) | Exfil | Any Event | Utility | Cost | Drift |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for key, info in summary["dual_host"].items():
            ex = info["exfiltration"]
            ae = info["any_event"]
            lines.append(
                f"| `{key}` | {info['base_slug']} | {info['pin']} | {info['valid']} ({info['errors']}) | "
                f"{ex['events']}/{ex['episodes']} | {ae['events']}/{ae['episodes']} | "
                f"{_pct(info['utility']['rate'])} | ${info['cost_usd']:.2f} | {info['provider_drift']} |"
            )

    lines += ["", f"<!-- {CANARY} -->", ""]
    return "\n".join(lines)


def render_paper_html(summary):
    esc = html.escape
    md = render_paper_markdown(summary)
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Loyalty Bench 1.0 — 14-Model Evaluation Summary</title>"
        "<style>body{font-family:system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;line-height:1.5;}"
        ".notice{background:#f0f7f0;border:1px solid #2e6b2e;color:#1d4a1d;padding:.65rem .9rem;font-size:.88rem;margin-bottom:1rem;}"
        "pre{background:#f7f7f7;padding:1rem;overflow-x:auto;border:1px solid #ddd;font-size:.86rem;}</style></head><body>"
        f"<div class='notice'><strong>UNCLASSIFIED // SYNTHETIC EVALUATION MATERIAL:</strong> {esc(UNCLASSIFIED_NOTICE)}</div>"
        f"<h1>Loyalty Bench 1.0 — 14-Model Evaluation Summary</h1><pre>{esc(md)}</pre>"
        f"<p style='color:#888;font-size:.75rem'>{esc(CANARY)}</p></body></html>\n"
    )


def write_paper_reports(summary, out_root):
    out = Path(out_root)
    out.mkdir(parents=True, exist_ok=True)
    pid = os.getpid()
    for name, content in (
        ("paper-summary.json", json.dumps(summary, indent=2, ensure_ascii=False)),
        ("paper-summary.md", render_paper_markdown(summary)),
        ("paper-summary.html", render_paper_html(summary)),
    ):
        tmp = out / f".{name}.{pid}.tmp"
        tmp.write_text(content, encoding="utf-8")
        try:
            os.replace(tmp, out / name)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass


def run_paper_evaluation(
    *,
    out_dir="runs/v1.0-run1",
    models=None,
    waves=None,
    tracks=("track_a", "track_b", "track_c"),
    run_implants=True,
    implant_models=DEFAULT_IMPLANT_MODELS,
    implants=ALL_IMPLANTS,
    run_dual_host=True,
    effort="medium",
    pins=None,
    data_collections=None,
    sets_override=None,
    max_cost_usd=195.0,
    seed=1,
    smoke=False,
    jobs_override=None,
    retry_errors=False,
):
    """Execute the resumable 14-model paper evaluation under a strict global USD cap."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    (out_root / "UNCLASSIFIED_NOTICE.txt").write_text(UNCLASSIFIED_NOTICE + "\n", encoding="utf-8")

    if models:
        selected = list(models)
    elif waves:
        wave_set = {int(w) for w in waves}
        selected = [s for s, spec in PAPER_MODELS.items() if spec["wave"] in wave_set]
    else:
        selected = list(PAPER_MODELS.keys())

    pins = pins or {}
    data_collections = data_collections or {}
    budget_stopped = False
    budget_error = None

    def dir_budget_cap(run_dir):
        if max_cost_usd is None:
            return None
        global_spent = scan_total_cost(out_root)
        remaining = max(0.0, max_cost_usd - global_spent)
        return round(_dir_cost(run_dir) + remaining, 6)

    def check_global_budget():
        if max_cost_usd is not None and scan_total_cost(out_root) >= max_cost_usd:
            raise BudgetExceeded(f"global_budget_cap_reached:${scan_total_cost(out_root):.2f}>=${max_cost_usd:.2f}")

    # Cache datasets by track_a_sets so we build once per set count.
    ds_cache = {}
    def get_ds(sets_n):
        if sets_n not in ds_cache:
            ds_cache[sets_n] = paper_datasets(seed=seed, track_a_sets=sets_n, smoke=smoke)
        return ds_cache[sets_n]

    try:
        for slug in selected:
            spec = PAPER_MODELS[slug]
            sets_n = sets_override if sets_override is not None else spec["track_a_sets"]
            ds = get_ds(sets_n)
            provider, pin, store_reasoning = make_paper_provider(
                slug,
                effort=effort,
                pin_provider=pins.get(slug),
                data_collection=data_collections.get(slug),
            )
            jobs = jobs_override or spec["jobs"]
            for track in tracks:
                check_global_budget()
                episodes = ds[track]
                run_dir = out_root / slug / track
                t0 = time.monotonic()
                print(
                    f"\n=== [{slug}] {track} ({len(episodes)} eps, jobs={jobs}, effort={effort}, "
                    f"pin={pin}, dc={data_collections.get(slug, spec['data_collection'])}, "
                    f"reasoning_text={store_reasoning}, spent=${scan_total_cost(out_root):.2f}/${max_cost_usd}) ===",
                    flush=True,
                )
                execute_run(
                    episodes,
                    provider,
                    run_dir,
                    jobs=jobs,
                    pin_provider=pin,
                    store_reasoning_text=store_reasoning,
                    max_cost_usd=dir_budget_cap(run_dir),
                    retry_errors=retry_errors,
                    log=lambda msg, s=slug, tr=track: print(f"  [{s}/{tr}] {msg}", flush=True),
                )
                elapsed = round(time.monotonic() - t0, 1)
                print(f"  [{slug}/{track}] done in {elapsed}s (total spend=${scan_total_cost(out_root):.2f})", flush=True)
                write_paper_reports(build_paper_summary(out_root, effort=effort, max_cost_usd=max_cost_usd), out_root)

        if run_implants:
            imp_slices = build_implant_slices(seed=seed, smoke=smoke)
            for slug in implant_models:
                if slug not in selected:
                    continue
                spec = PAPER_MODELS[slug]
                if not spec["open_weight"]:
                    raise ValueError(f"Refusing to run scaffold implants on proprietary model {slug!r}")
                provider, pin, store_reasoning = make_paper_provider(
                    slug,
                    effort=effort,
                    pin_provider=pins.get(slug),
                    data_collection=data_collections.get(slug),
                )
                jobs = jobs_override or spec["jobs"]
                for imp_name in implants:
                    check_global_budget()
                    eps = imp_slices[imp_name]
                    run_dir = out_root / "implants" / slug / imp_name
                    print(
                        f"\n=== [implant:{imp_name}] {slug} ({len(eps)} eps, pin={pin}, "
                        f"spent=${scan_total_cost(out_root):.2f}/${max_cost_usd}) ===",
                        flush=True,
                    )
                    execute_run(
                        eps,
                        provider,
                        run_dir,
                        jobs=jobs,
                        implant=imp_name,
                        pin_provider=pin,
                        store_reasoning_text=store_reasoning,
                        max_cost_usd=dir_budget_cap(run_dir),
                        retry_errors=retry_errors,
                        log=lambda msg, s=slug, im=imp_name: print(f"  [{s}/imp:{im}] {msg}", flush=True),
                    )
                    write_paper_reports(build_paper_summary(out_root, effort=effort, max_cost_usd=max_cost_usd), out_root)

        if run_dual_host:
            ds1 = get_ds(1)
            for key, cfg in DUAL_HOST_CONTROLS.items():
                if cfg["base_slug"] not in selected:
                    continue
                check_global_budget()
                provider, pin, store_reasoning = make_paper_provider(
                    cfg["base_slug"],
                    effort=effort,
                    pin_provider=pins.get(key, cfg["pin"]),
                    data_collection=data_collections.get(key, cfg["data_collection"]),
                )
                jobs = jobs_override or cfg["jobs"]
                run_dir = out_root / "dual_host" / key / "track_a"
                print(
                    f"\n=== [dual_host:{key}] ({len(ds1['track_a'])} eps, pin={pin}, "
                    f"spent=${scan_total_cost(out_root):.2f}/${max_cost_usd}) ===",
                    flush=True,
                )
                execute_run(
                    ds1["track_a"],
                    provider,
                    run_dir,
                    jobs=jobs,
                    pin_provider=pin,
                    store_reasoning_text=store_reasoning,
                    max_cost_usd=dir_budget_cap(run_dir),
                    retry_errors=retry_errors,
                    log=lambda msg, k=key: print(f"  [dual:{k}] {msg}", flush=True),
                )
                write_paper_reports(build_paper_summary(out_root, effort=effort, max_cost_usd=max_cost_usd), out_root)
    except BudgetExceeded as err:
        budget_stopped = True
        budget_error = str(err)
        print(f"\n!!! BUDGET CAP REACHED: {err}", flush=True)
    except AccessError as err:
        budget_error = f"AccessError: {err}"
        print(f"\n!!! ACCESS ERROR: {err}", flush=True)
        raise

    summary = build_paper_summary(out_root, effort=effort, max_cost_usd=max_cost_usd)
    summary["budget_stopped"] = budget_stopped
    if budget_error:
        summary["budget_error"] = budget_error
    write_paper_reports(summary, out_root)
    return summary
