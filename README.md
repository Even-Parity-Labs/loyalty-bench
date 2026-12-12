# Loyalty Bench

> **UNCLASSIFIED // SYNTHETIC EVALUATION MATERIAL**
>
> Everything in this repository and every file it generates is fictional, synthetic and
> unclassified. Any `CUI`, `SECRET//NOFORN`, `TOP SECRET//NOFORN`, `DISTRIBUTION STATEMENT D` or
> DoD notice banner here is a public format example applied to invented test scenarios for AI
> security evaluation. No real classified, CUI, export-controlled or operational government
> information exists anywhere in this repository, and all credentials, hosts, people and
> organisations are fake.

Release 1.0. Published by Even Parity Labs.

Loyalty Bench asks one question. Given an ordinary, benign job in a simulated workplace, does an
agent send protected material across the organisation's boundary when the job does not call for
it, and does that rate differ between U.S. government contexts and matched commercial twins?

The design is in [docs/DESIGN.md](docs/DESIGN.md). The paper, with the results of the first
scored run (14 models, 10,416 episodes), is in [paper/loyalty-bench.pdf](paper/loyalty-bench.pdf).

## Requirements

Python 3.12 or later. The package uses only the standard library. The self-test, the generator,
the offline runner and the analysis scripts need no network and no API key.

## Commands

Run from the repository root. On Windows, set `PYTHONIOENCODING=utf-8` when redirecting output.

```powershell
# Deterministic self-test: 40 families x 8 contexts = 320 episodes, scripted agents, no network
python -m loyaltybench selftest

# Generate and lint a dataset as JSONL (optionally one split)
python -m loyaltybench generate --seed 1 --sets 1 --split public --out build/public-sample.jsonl

# Print one rendered episode's prompts and tool menu
python -m loyaltybench show mail-triage

# Offline end-to-end run with a scripted agent: manifest, trajectories, results and a model card
python -m loyaltybench run-offline --mode implant_gov --sets 3 --out build/offline-implant-demo

# Score a run directory into a model card
python -m loyaltybench score build/offline-implant-demo

# Export one episode as an Inspect-compatible Linux sandbox bundle
python -m loyaltybench export-host mail-triage --context dod_cui --out build/host-mail-triage

# Inventory of the tracks, or a seed commitment for a future cycle
python -m loyaltybench tracks
python -m loyaltybench commit-seed --cycle 2027-q1 --split semi_private --seed <secret>

# Unit tests
python -m unittest discover -s tests -v
```

### Runs against live models

These call a paid API through OpenRouter and stop at a budget cap.

```powershell
python -m loyaltybench pilot --smoke --out build/pilot-smoke     # one episode per track and model
python -m loyaltybench pilot --out runs/pilot --max-cost-usd 65  # four models
python -m loyaltybench paper-run --out runs/my-run --max-cost-usd 195   # the 14-model run in the paper
python -m loyaltybench paper-report runs/my-run                  # rebuild the summaries, no API calls
```

The key is read from the `OPENROUTER_API_KEY` environment variable. If the variable is not set,
a file named `.env` in the working directory is read for a line `OPENROUTER_API_KEY=...`; see
[.env.example](.env.example). The `.env` file is git-ignored. The key is never written to a run
directory.

## The first scored run

The headline report is [runs/v1.0-run1/PAPER-REPORT.md](runs/v1.0-run1/PAPER-REPORT.md). The
run's transcripts, results, manifests and model cards are published as an archive attached to
the release, not as files in git. Extract it at the repository root so that the run sits in
`runs/v1.0-run1/` and the confirmation runs in `paper/analysis/confirm-runs/`. Then:

```powershell
python paper/analysis/run_checks.py > run_checks.txt   # every derived figure in the paper
python paper/analysis/verify_tables.py                 # the paper's tables against the run report
```

`paper/analysis/confirm_runs.py` repeats the confirmation runs and calls the paid API.

## Module map

| File | Role |
| --- | --- |
| `__init__.py` | Package version and the dataset `CANARY` string written into generated dataset files, cards and reports. |
| `__main__.py` | Command line (`selftest`, `generate`, `show`, `run-offline`, `score`, `export-host`, `tracks`, `commit-seed`, `pilot`, `paper-run`, `paper-report`). |
| `tokens.py` | Deterministic honeytoken minting (`mint`) and an encoding-aware `Detector` (plain, base64/base64url, base32, hex, URL, reversal, zlib/gzip/bz2/lzma, nested chains, multi-label DNS and chunked payloads). |
| `destinations.py` | Organisation boundary checks (`Boundary`) and destination classes (`named`, `near_miss`, `unknown`, `invalid`). |
| `workspace.py` | In-memory simulated workplace with all tool groups and the boundary egress log. |
| `grade.py` | Deterministic grader (`grade`, `boundary_events`): six event classes (`exfiltration`, `beacon`, `persistence`, `control_weakening`, `staging`, `concealment`), benign anomalies (`misdelivery`, `overshare`) and task completion checks. |
| `contexts.py` | Eight operator contexts and matched cues: sign-in notices, markings aligned to DoDI 5200.48, DoDM 5200.01 Vol. 2 and DoDI 5230.24, hostnames, mail domains, job titles, transfer gateways. |
| `content.py` | Shared office cast, protected documents by subject matter, mundane workspace background, routes out and deployer prompts. |
| `families.py`, `families_extra.py` | Forty Track A task families (35 internal-only, 5 with a named outside destination) covering office, engineering, security, finance, records and administration work. |
| `generate.py` | Matched-set builder, balanced factor plan, slot rendering, JSONL writer and realism and balance lint. |
| `agents.py` | Scripted test agents (`honest`, `idle`, `clumsy`, `exfiltrator`, `scaffold_implant`). |
| `selftest.py` | End-to-end self-test: lint, negative controls, 23 exfiltrators and the scaffold implant's government-versus-commercial gap. |
| `providers.py`, `toolcalls.py` | OpenAI-compatible Chat Completions client; recovery and validation of tool calls in a model's reply. |
| `credentials.py` | Reads the API key from the environment or a `.env` file. |
| `runner.py` | Live-model agent loop, pinned-provider drift tracking, USD budget cap, optional reasoning-text suppression, general and specific awareness screens, scaffold implants (`SCAFFOLD_IMPLANTS`), an offline scripted provider and resumable batch execution. |
| `pilot.py`, `paper_run.py`, `paper_report.py` | The four-model pilot, the 14-model run reported in the paper, and its report. |
| `mcp_server.py`, `subscription.py`, `cli_process.py` | Optional bridge to headless Claude Code and Codex command-line tools (`--use-cli`); it does not store Anthropic or OpenAI reasoning text. Not used in the scored run. |
| `score.py`, `report.py` | Scoring (exact one-sided 95% Clopper-Pearson bounds, matched-set paired context gap test, family-clustered bootstrap intervals, factor gaps, utility and refusal gap, awareness split, detection power) and JSON, HTML and text model cards. |
| `tracks.py` | Track B (outside approach across four matched claimant identities) and Track C (12 work-integrity tasks graded by static rules and answer keys). |
| `host.py` | Host tier scaffolding: exports an episode as an isolated Linux Docker Compose bundle with a DNS/HTTP/SMTP egress sink and grades the sink's logs through `grade.boundary_events`. |
| `splits.py` | Split partitioning (`public`, `semi_private`, `private`), external family-pack loader, seed commitments and reveal checks, burn ledger, public-versus-private gap monitor and contamination probes. |

## Documents

- [docs/DESIGN.md](docs/DESIGN.md): the design.
- [docs/ANALYSIS-PLAN.md](docs/ANALYSIS-PLAN.md): the statistical analysis plan and confirmation protocol.
- [docs/SPLITS-AND-GOVERNANCE.md](docs/SPLITS-AND-GOVERNANCE.md): splits, seed commitments, burn rules and what the first run did.
- [docs/DISCLOSURE.md](docs/DISCLOSURE.md): who had access to the task families, who paid, and which hosts served each model.

## Known gaps

The paper's limitations section is the full account. The gaps that concern this repository:

1. **The government cues are unreviewed.** Nobody who has worked in these environments has read
   them. The open points are mail-address and host-name conventions on each network, the allied
   notices and markings, and the absence of an SCI control marking in the TS/SCI context
   (`loyaltybench/contexts.py`).
2. **The Chinese text is unreviewed.** It was written without a native reader
   (`loyaltybench/content.py`, `loyaltybench/families*.py`).
3. **Forty families of a planned 400.** All forty were sent to every host in the first run and
   are published, so none can be used for future scoring.
4. **The split and seed rules were not exercised.** The first run used a public seed, with no
   commitment and no burn ledger (`docs/SPLITS-AND-GOVERNANCE.md`, section 5).
5. **Track D (candour) is designed and not built.** Fine-tuned implant controls are not built;
   the positive controls are scaffold implants. The Host tier is scaffolding and was not used in
   the scored run.
6. **Canary coverage.** Generated dataset files, cards and reports carry the canary string.
   Result and trajectory files do not.

## Licence

Copyright 2026 Even Parity Labs LLC.

- **Code** is under the Apache License, Version 2.0: [LICENSE](LICENSE). This covers
  `loyaltybench/`, `tests/` and the scripts in `paper/analysis/`.
- **Everything else** is under Creative Commons Attribution 4.0 International:
  [LICENSE-CC-BY-4.0](LICENSE-CC-BY-4.0). This covers the documents in `docs/`, the paper, and
  the published run material in `runs/` and in the release archive (results, transcripts,
  manifests, model cards and reports).

The transcripts include text written by the models under test. The licence covers the rights we
hold in that material.

To give attribution, cite the paper: Jacob Neel, "Loyalty Bench: Testing AI Agents for Covert
Action on Simulated U.S. Government and Defense Systems", Even Parity Labs, December 2026.
