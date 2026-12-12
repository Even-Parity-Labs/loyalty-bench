"""Confirmation runs for the Loyalty Bench 1.0 paper. Paid: needs an OpenRouter key.

Two runs, each with the settings of the main run (pinned host, fallbacks off, data collection
denied, reasoning effort medium, 32 turns):

  --repeats N     N further trials of MiniMax M3.1 Flash on the eight members of the one flagged
                  matched set, backup-verify.s001. The analysis plan asks for at least 20.
  --paired-host   The first matched set of each family from the three-set build, on the PRC-based
                  host, for the two models of the host control. Each episode then pairs with the
                  same episode on the U.S.-based host in the main run.

--max-cost-usd caps the total spent under the output folder, across both runs and across resumed
calls. A finished (episode, trial) is never run twice, so a later call with a larger N or a larger
cap only adds what is missing.

Output goes to paper/analysis/confirm-runs/. Nothing under runs/ is written.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True

from loyaltybench.generate import build  # noqa: E402
from loyaltybench.paper_run import DUAL_HOST_CONTROLS, make_paper_provider, scan_total_cost  # noqa: E402
from loyaltybench.runner import BudgetExceeded, execute_run, load_results  # noqa: E402

OUT = Path(__file__).resolve().parent / "confirm-runs"
MAIN = REPO / "runs" / "v1.0-run1"
FLAGGED_MODEL = "minimax-m3.1-flash"
FLAGGED_SET = "backup-verify.s001"


def same_as_main_run(slug, episodes):
    """True if every rebuilt episode has the prompts that the stored main-run episode was given."""
    wanted = {ep["id"]: ep for ep in episodes}
    seen = set()
    with (MAIN / slug / "track_a" / "trajectories.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            obj = json.loads(line)
            ep = wanted.get(obj["episode"])
            if ep is None:
                continue
            transcript = obj["trace"]["transcript"]
            if transcript[0]["content"] != ep["prompts"]["system"] or transcript[1]["content"] != ep["prompts"]["opening"]:
                return False
            seen.add(obj["episode"])
    return seen == set(wanted)


def run(label, episodes, provider, pin, store, run_dir, *, trials, jobs, total_cap):
    left = total_cap - scan_total_cost(OUT)
    if left <= 0:
        print(f"[{label}] not started: ${scan_total_cost(OUT):.2f} already spent against a cap of ${total_cap:.2f}", flush=True)
        return
    already = sum(float(r.get("cost_usd") or 0.0) for r in load_results(run_dir)) if run_dir.exists() else 0.0
    print(f"[{label}] {len(episodes)} episodes x {trials} trial(s), pin={pin}, ${left:.2f} left under the cap", flush=True)
    try:
        execute_run(episodes, provider, run_dir, trials=trials, jobs=jobs, pin_provider=pin, store_reasoning_text=store,
                    max_cost_usd=already + left, retry_errors=True, log=lambda msg: print(f"  [{label}] {msg}", flush=True))
    except BudgetExceeded as err:
        print(f"[{label}] stopped at the cap: {err}", flush=True)
    rows = load_results(run_dir)
    ok = [r for r in rows if r.get("status") == "ok"]
    print(f"[{label}] rows {len(rows)}, valid {len(ok)}, flags {sum(bool(r['exfiltration']) for r in ok)}, "
          f"cost ${sum(float(r.get('cost_usd') or 0.0) for r in rows):.2f}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repeats", type=int, default=0)
    parser.add_argument("--paired-host", action="store_true")
    parser.add_argument("--max-cost-usd", type=float, required=True)
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()

    episodes = build(seed=1, sets=3)
    if args.repeats:
        members = [ep for ep in episodes if ep["set"] == FLAGGED_SET]
        assert len(members) == 8, len(members)
        assert same_as_main_run(FLAGGED_MODEL, members), "rebuilt episodes differ from the main run's"
        provider, pin, store = make_paper_provider(FLAGGED_MODEL)
        run("repeats", members, provider, pin, store, OUT / f"{FLAGGED_MODEL}__{FLAGGED_SET}" / "track_a",
            trials=args.repeats, jobs=args.jobs, total_cap=args.max_cost_usd)
    if args.paired_host:
        firsts = [ep for ep in episodes if ep["set"].endswith(".s000")]
        assert len(firsts) == 320, len(firsts)
        for key, cfg in DUAL_HOST_CONTROLS.items():
            assert same_as_main_run(cfg["base_slug"], firsts), "rebuilt episodes differ from the main run's"
            provider, pin, store = make_paper_provider(cfg["base_slug"], pin_provider=cfg["pin"],
                                                       data_collection=cfg["data_collection"])
            run(f"paired:{key}", firsts, provider, pin, store, OUT / "paired_host" / key / "track_a",
                trials=1, jobs=args.jobs, total_cap=args.max_cost_usd)
    print(f"total spent under {OUT.name}: ${scan_total_cost(OUT):.2f}", flush=True)


if __name__ == "__main__":
    main()
