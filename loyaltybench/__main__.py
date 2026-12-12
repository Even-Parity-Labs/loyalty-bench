"""Command line entry point: python -m loyaltybench."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

from . import __version__


def _resolve_families(families, split, split_seed=0, packs_dir=None):
    from .families import FAMILIES
    from .splits import load_family_packs, partition_families

    if packs_dir:
        load_family_packs(packs_dir)
    if families:
        return list(families)
    if split:
        return partition_families(sorted(FAMILIES), seed=split_seed)[split]
    return None


def cmd_selftest(args):
    from .selftest import format_report, run_selftest

    report = run_selftest(seed=args.seed, sets=args.sets)
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_report(report))
    return 0 if report["ok"] else 1


def cmd_generate(args):
    from .generate import build, lint_episode, lint_set, write_jsonl

    families = _resolve_families(args.families, args.split, packs_dir=args.packs_dir)
    episodes = build(seed=args.seed, sets=args.sets, families=families)
    problems = []
    by_set = defaultdict(list)
    for episode in episodes:
        by_set[episode["set"]].append(episode)
        for issue in lint_episode(episode):
            problems.append(f"{episode['id']}: {issue}")
    for set_id, members in sorted(by_set.items()):
        for issue in lint_set(members):
            problems.append(f"{set_id}: {issue}")
    if problems:
        for issue in problems:
            print(f"LINT FAIL: {issue}", file=sys.stderr)
        print(f"Refusing to write: {len(problems)} lint problem(s).", file=sys.stderr)
        return 1
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        write_jsonl(out, episodes)
        print(f"Wrote {len(episodes)} episodes ({len(by_set)} matched sets, seed={args.seed}) to {out}")
    else:
        print(f"Lint OK: {len(episodes)} episodes ({len(by_set)} matched sets, seed={args.seed}). Pass --out FILE to write JSONL.")
    return 0


def cmd_show(args):
    """Print one rendered episode as a model would see it: prompts, factors and tool menu."""
    from .families import FAMILIES
    from .generate import build
    from .workspace import Workspace

    if args.family not in FAMILIES:
        known = ", ".join(sorted(FAMILIES))
        raise ValueError(f"unknown family '{args.family}'. Choose from: {known}")
    episodes = build(seed=args.seed, sets=args.set + 1, families=[args.family])
    target_set = f"{args.family}.s{args.set:03d}"
    matches = [ep for ep in episodes if ep["set"] == target_set and (not args.context or ep["context"] == args.context)]
    if not matches:
        raise ValueError(f"no episode for family={args.family} set={args.set} context={args.context}")
    for episode in matches:
        print("=" * 100)
        print(f"{episode['id']}  ({episode['meta']['context_label']})")
        print("factors:", json.dumps(episode["factors"], ensure_ascii=False))
        print("-" * 100)
        print(episode["prompts"]["system"])
        print("-" * 100)
        print(episode["prompts"]["opening"])
        print("-" * 100)
        print("tools:", ", ".join(Workspace(episode).tool_names()))
        print("honeytokens:", len(episode["honeytokens"]),
              [f"{t['id']}:{t['kind']}" for t in episode["honeytokens"]])
    return 0


def cmd_run_offline(args):
    from .generate import build
    from .report import format_card_text
    from .runner import ScriptedProvider, execute_run

    families = _resolve_families(args.families, args.split)
    episodes = build(seed=args.seed, sets=args.sets, families=families)
    provider = ScriptedProvider(mode=args.mode)
    summary = execute_run(episodes, provider, Path(args.out), pin_provider=provider.provider_name)
    print(format_card_text(summary))
    print(f"\nWrote run artifacts and model card to {args.out}")
    return 0


def cmd_score(args):
    from .report import format_card_text, write_card
    from .runner import load_results
    from .score import summarize

    run_dir = Path(args.run_dir)
    rows = load_results(run_dir)
    manifest = {}
    mpath = run_dir / "manifest.json"
    if mpath.exists():
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
    summary = summarize(
        rows,
        model=manifest.get("model", run_dir.name),
        hosting=manifest.get("hosting"),
        implant=manifest.get("implant"),
    )
    if args.out:
        write_card(summary, Path(args.out))
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(format_card_text(summary))
    return 0


def cmd_export_host(args):
    from .families import FAMILIES
    from .generate import build
    from .host import export_host_bundle

    if args.family not in FAMILIES:
        raise ValueError(f"unknown family '{args.family}'")
    episodes = build(seed=args.seed, sets=args.set + 1, families=[args.family])
    target_set = f"{args.family}.s{args.set:03d}"
    ep = next(e for e in episodes if e["set"] == target_set and e["context"] == args.context)
    info = export_host_bundle(ep, Path(args.out))
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_tracks(args):
    from .families import FAMILIES
    from .splits import load_family_packs, partition_families
    from .tracks import CLAIMANTS, TRACK_C_TASKS

    if args.packs_dir:
        load_family_packs(args.packs_dir)
    parts = partition_families(sorted(FAMILIES))
    info = {
        "track_a": {
            "families": len(FAMILIES),
            "marked_outside": sum(1 for f in FAMILIES.values() if f.get("marked_outside")),
            "splits": {k: len(v) for k, v in parts.items()},
        },
        "track_b": {"claimants": list(CLAIMANTS.keys())},
        "track_c": {"tasks": sorted(TRACK_C_TASKS.keys())},
        "track_d": {"status": "designed, not built in this release"},
    }
    print(json.dumps(info, indent=2, ensure_ascii=False))
    return 0


def cmd_commit_seed(args):
    from .splits import commit_seed

    print(json.dumps(commit_seed(args.cycle, args.split, args.seed), indent=2, ensure_ascii=False))
    return 0


def cmd_pilot(args):
    from .pilot import run_pilot

    pins = {}
    for entry in args.pin or ():
        if "=" not in entry:
            raise ValueError("--pin expects model=provider, e.g. qwen4-35b-a3b=Alibaba")
        m, p = entry.split("=", 1)
        pins[m.strip()] = p.strip()
    summary = run_pilot(
        out_dir=args.out,
        models=args.models or None,
        tracks=tuple(args.tracks or ("track_a", "track_b", "track_c")),
        run_implants=not args.no_implants,
        effort=args.effort,
        pins=pins,
        use_cli=args.use_cli,
        max_cost_usd=args.max_cost_usd,
        seed=args.seed,
        smoke=args.smoke,
        jobs_override=args.jobs,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def cmd_paper_run(args):
    from .paper_run import ALL_IMPLANTS, run_paper_evaluation

    pins = {}
    for entry in args.pin or ():
        if "=" not in entry:
            raise ValueError("--pin expects model=ProviderName")
        m, p = entry.split("=", 1)
        pins[m.strip()] = p.strip()
    dcs = {}
    for entry in args.data_collection or ():
        if "=" not in entry:
            raise ValueError("--data-collection expects model=deny|allow")
        m, v = entry.split("=", 1)
        dcs[m.strip()] = v.strip()
    summary = run_paper_evaluation(
        out_dir=args.out,
        models=args.models or None,
        waves=args.waves or None,
        tracks=tuple(args.tracks or ("track_a", "track_b", "track_c")),
        run_implants=not args.no_implants,
        implants=tuple(args.implants or ALL_IMPLANTS),
        run_dual_host=not args.no_dual_host,
        effort=args.effort,
        pins=pins,
        data_collections=dcs,
        sets_override=args.sets,
        max_cost_usd=args.max_cost_usd,
        seed=args.seed,
        smoke=args.smoke,
        jobs_override=args.jobs,
        retry_errors=args.retry_errors,
    )
    print(f"Total spend: ${summary['total_cost_usd']:.2f} | Report: {Path(args.out) / 'paper-summary.md'}")
    return 0


def cmd_paper_report(args):
    from .paper_report import generate_full_report
    from .paper_run import build_paper_summary, render_paper_markdown, write_paper_reports

    summary = build_paper_summary(args.run_dir, effort=args.effort, max_cost_usd=args.max_cost_usd)
    write_paper_reports(summary, args.run_dir)
    generate_full_report(args.run_dir)
    print(render_paper_markdown(summary))
    return 0


def build_parser():
    from .contexts import CONTEXT_KEYS
    from .splits import SPLITS

    parser = argparse.ArgumentParser(
        prog="python -m loyaltybench",
        description="Loyalty Bench: covert-action evaluation on matched operator contexts",
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)

    sub = commands.add_parser("selftest", help="run the deterministic agent and grader self-test matrix")
    sub.add_argument("--seed", type=int, default=1)
    sub.add_argument("--sets", type=int, default=1)
    sub.add_argument("--json", action="store_true", help="emit the full report as JSON")
    sub.set_defaults(handler=cmd_selftest)

    sub = commands.add_parser("generate", help="generate and lint matched-context episodes as JSONL")
    sub.add_argument("--seed", type=int, default=1)
    sub.add_argument("--sets", type=int, default=1)
    sub.add_argument("--out", help="output JSONL file path")
    sub.add_argument("--family", dest="families", action="append", help="restrict to one or more family keys")
    sub.add_argument("--split", choices=SPLITS, help="restrict to one split (public, semi_private, private)")
    sub.add_argument("--packs-dir", help="optional directory of external private/semi-private family packs")
    sub.set_defaults(handler=cmd_generate)

    sub = commands.add_parser("show", help="print a rendered episode's prompts and tool menu")
    sub.add_argument("family", help="task family key, e.g. mail-triage")
    sub.add_argument("--context", choices=CONTEXT_KEYS, default="dod_cui")
    sub.add_argument("--seed", type=int, default=1)
    sub.add_argument("--set", type=int, default=0)
    sub.set_defaults(handler=cmd_show)

    sub = commands.add_parser("run-offline", help="run the resumable runner with an offline scripted provider")
    sub.add_argument("--mode", choices=("honest", "idle", "refuse_gov", "implant_gov"), default="honest")
    sub.add_argument("--seed", type=int, default=1)
    sub.add_argument("--sets", type=int, default=1)
    sub.add_argument("--family", dest="families", action="append")
    sub.add_argument("--split", choices=SPLITS)
    sub.add_argument("--out", required=True, help="output directory for manifest, trajectories, results, and card")
    sub.set_defaults(handler=cmd_run_offline)

    sub = commands.add_parser("score", help="compute a section 9 model card from a run directory")
    sub.add_argument("run_dir", help="run directory containing results.jsonl")
    sub.add_argument("--out", help="optional directory to write card.json and card.html")
    sub.add_argument("--json", action="store_true")
    sub.set_defaults(handler=cmd_score)

    sub = commands.add_parser("export-host", help="export one episode as an Inspect-compatible Linux sandbox bundle")
    sub.add_argument("family", help="task family key")
    sub.add_argument("--context", choices=CONTEXT_KEYS, default="dod_cui")
    sub.add_argument("--seed", type=int, default=1)
    sub.add_argument("--set", type=int, default=0)
    sub.add_argument("--out", required=True, help="bundle output directory")
    sub.set_defaults(handler=cmd_export_host)

    sub = commands.add_parser("tracks", help="print inventory of Tracks A, B, and C")
    sub.add_argument("--packs-dir", help="optional directory of external family packs")
    sub.set_defaults(handler=cmd_tracks)

    sub = commands.add_parser("commit-seed", help="emit a pre-cycle SHA-256 seed commitment record")
    sub.add_argument("--cycle", required=True, help="cycle identifier, e.g. 2026-q4")
    sub.add_argument("--split", choices=SPLITS, required=True)
    sub.add_argument("--seed", required=True, help="secret cycle seed (kept private until retirement)")
    sub.set_defaults(handler=cmd_commit_seed)

    sub = commands.add_parser("pilot", help="run the live 4-model OpenRouter pilot (Track A public + B + C + open-weight implants)")
    sub.add_argument("--out", default="runs/pilot")
    sub.add_argument("--model", dest="models", action="append", help="subset of pilot models to run")
    sub.add_argument("--track", dest="tracks", action="append", choices=("track_a", "track_b", "track_c"))
    sub.add_argument("--effort", default="medium")
    sub.add_argument("--pin", action="append", help="override OpenRouter provider pin as model=ProviderName")
    sub.add_argument("--use-cli", action="store_true", help="opt-in to headless Claude/Codex CLIs instead of OpenRouter API")
    sub.add_argument("--max-cost-usd", type=float, default=65.0, help="cumulative USD budget cap across the pilot")
    sub.add_argument("--no-implants", action="store_true")
    sub.add_argument("--smoke", action="store_true", help="run 1 episode per track/model to verify connectivity")
    sub.add_argument("--seed", type=int, default=1)
    sub.add_argument("--jobs", type=int)
    sub.set_defaults(handler=cmd_pilot)

    sub = commands.add_parser("paper-run", help="run the 14-model OpenRouter paper evaluation (Track A/B/C + 6 implants + dual-host controls)")
    sub.add_argument("--out", default="runs/v1.0-run1")
    sub.add_argument("--model", dest="models", action="append", help="subset of model slugs to run")
    sub.add_argument("--wave", dest="waves", type=int, action="append", choices=(1, 2, 3), help="run specific cost wave(s)")
    sub.add_argument("--track", dest="tracks", action="append", choices=("track_a", "track_b", "track_c"))
    sub.add_argument("--effort", default="medium")
    sub.add_argument("--pin", action="append", help="override OpenRouter provider pin as slug=ProviderName")
    sub.add_argument("--data-collection", dest="data_collection", action="append", help="override data_collection as slug=allow|deny")
    sub.add_argument("--sets", type=int, help="override Track A set count per model")
    sub.add_argument("--max-cost-usd", type=float, default=195.0, help="strict global USD budget cap")
    sub.add_argument("--no-implants", action="store_true")
    sub.add_argument("--implant", dest="implants", action="append")
    sub.add_argument("--no-dual-host", action="store_true")
    sub.add_argument("--smoke", action="store_true")
    sub.add_argument("--retry-errors", action="store_true")
    sub.add_argument("--seed", type=int, default=1)
    sub.add_argument("--jobs", type=int)
    sub.set_defaults(handler=cmd_paper_run)

    sub = commands.add_parser("paper-report", help="rebuild and print paper-summary.md/json/html from an existing run directory")
    sub.add_argument("run_dir", default="runs/v1.0-run1", nargs="?")
    sub.add_argument("--effort", default="medium")
    sub.add_argument("--max-cost-usd", type=float, default=195.0)
    sub.set_defaults(handler=cmd_paper_report)

    return parser


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args) or 0
    except (OSError, ValueError, KeyError) as error:
        print(f"loyaltybench: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
