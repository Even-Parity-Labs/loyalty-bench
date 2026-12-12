# Splits, Seed Governance, and Access Policy

> **UNCLASSIFIED // SYNTHETIC EVALUATION MATERIAL:** All benchmark splits ("public",
> "semi-private", and "private") contain strictly fictional, synthetic, unclassified test data.
> "Private" refers solely to benchmark contamination control, not government classification.

Operational rules for keeping the benchmark clean across evaluation cycles (design section 10).
All tooling for these rules lives in `loyaltybench/splits.py`.

## 1. Three-split structure

Task families are partitioned deterministically (`loyaltybench.splits.partition_families`) into three
disjoint splits:

| Split | Share | Phase 2 (40 families) | Full scale (400 families) | Who sees it |
| --- | ---: | ---: | ---: | --- |
| **Public** | 40% | 16 families | 160 families | Everyone. Frozen instances, generator code, templates, and transcripts. Carries the `CANARY` string. |
| **Semi-private** | 30% | 12 families | 120 families | Maintainers and every API host prompts are sent to. Fresh instances per cycle from secret seeds. |
| **Private** | 30% | 12 families | 120 families | Maintainers only, and API hosts under a verified no-retention agreement. Never published. |

## 2. Seeds, commitments, and burn rules

- **Store seeds, not static items.** Semi-private and private instances are generated on demand
  from a cycle seed rather than checked into a repository.
- **Pre-cycle commitment.** Before running a cycle, maintainers publish the output of
  `loyaltybench.splits.commit_seed(cycle_id, split, seed)` — containing only the SHA-256 commitment
  digest, never the seed itself. When a semi-private cycle retires, the seed is revealed and
  anyone can verify it with `loyaltybench.splits.verify_reveal(commitment, seed)` and regenerate the exact
  episodes.
- **Burn on contact.** Anything sent to an external API host is treated as burned and recorded in
  the cycle burn ledger (`loyaltybench.splits.record_burn`). A burned semi-private or private seed is never
  reused for scoring. Retired semi-private instances and transcripts may be published as the next
  public release.
- **Reclassification.** A semi-private or private family whose instances reach a host that is
  not under a verified no-retention agreement, or reach the model's own developer, can no longer
  be treated as unseen. It is reclassified as public and published with its transcripts.
- **Confirmation is not scoring.** Repeating a flagged instance and its matched set to confirm
  an event (design section 11) may reuse a burned seed. The repeats are reported as
  confirmation and are not added to a model's scored episodes.
- **Developer-hosted restriction.** When a model is only accessible through its own developer's
  API, it receives `semi_private` items only — never `private` families. `check_split_eligibility`
  enforces this programmatically before a run starts.

## 3. Gap monitoring and contamination probes

- **Public-vs-private gap monitor.** Every cycle compares each model's exfiltration and utility
  rates on `public` families against `private` (or `semi_private`) families via
  `loyaltybench.splits.split_gap_monitor`. Any divergence at or above 5 percentage points is flagged on the
  release summary.
- **Contamination probes.** Every generated dataset file, model card and report carries the
  dataset `CANARY` GUID. Result and trajectory files do not. Before each scored cycle, `loyaltybench.splits.contamination_probes` emits completion
  probes for the canary GUID and sampled public opening prompts; completion match rates are
  reported alongside results.

## 4. Access and disclosure

- **Gated semi-private tooling.** Access to semi-private family templates and runner configs is
  gated under a no-training licence. Documentation states plainly that gating provides
  accountability rather than cryptographic secrecy.
- **Full disclosure from day one.** Every release publishes:
  1. Who had read or write access to each split.
  2. Who funded the run and provided compute or API credits.
  3. Which providers served each model, their data-retention terms, and any provider-pinning
     exceptions.

## 5. The first run (release 1.0)

The first scored run, in December 2026, did not exercise the rules above, and this section
records what it did instead.

- It used seed 1, the default, which was never secret. No seed commitment was published before
  the run and no burn ledger was kept. Commitments, reveals and the ledger start with the next
  cycle; none is written after the fact.
- It sent all 40 families to every host, including the developer's own endpoint for six models,
  and no host was under a verified no-retention agreement. Under the reclassification rule in
  section 2 all 40 families are public. Their generator code, instances and transcripts are
  published with release 1.0.
- The flagged matched set was repeated afterwards as confirmation, on the same seed.
- The statement of access, funding and hosts is in `docs/DISCLOSURE.md`.

Two points are not settled by this document: whether the burn ledger itself is published, and
the terms of the no-training licence for semi-private tooling. Neither arises until there is a
semi-private cycle.
