# Phoenix paper pilot v1 independent validation

Scope begins at `9511f148d285688cbd83520fd11d71615fcd4f4c` (tree `428d7d449bb6c844d9145dd96bf05ddf85a8596b`). PR #17 records 463 application passes with zero skips, and hosted authority and isolation checks. The raw-observation, replay queue and alias-dependence repairs remain baseline evidence. All review execution here uses disposable stores and fixtures. [Baseline CI](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46263972088)

## Scientific decision

**Predictive performance is BLOCKED.** No authorized, independently retained untouched market archive was supplied. The 78 legacy evaluations reached a maximum of 16 completed trades and had no positive PnL. Those windows remain consumed. Actual-paper engineering and synthetic detection cannot establish market advantage.

**Statistical release is BLOCKED by F16.** `RELEASED_PROTOCOLS` remains empty. The 30-session registered AR(1) null produced 25 false-positive families in 256 trials against a 0.05/12 family target. The new conditional design has a distinct identity and changes the null hypothesis. No frozen campaign, release code or risk parameter changed. [F16 original hold](STATISTICAL_RELEASE_HOLD.md) · [Prior horizon and sequential-design study](F16_HORIZON_AND_SEQUENTIAL_DESIGN.md)

The study `phoenix-shadow-conditional-e-v1` was frozen and pushed at `ee823d0659ac931ead68c3dfdc9e6afd4f0cc8cb` before running. Its manifest identity is `e8362b965c380f69276f8b042de01da0fddb1c6fd6113551faf98616a6991117`. The test uses scheduled looks 30, 60 and 120, a fixed Hoeffding e-value mixture and full-family Holm at 0.05/12. The claim is conditional nonpositive matched post-cost return and requires a valid fixed outcome bound. It supports arbitrary cross-comparison dependence under its hypotheses. A pilot notional cap supplies no such statistical bound.

| Synthetic case | Final events / 32,768 | Simultaneous 95% interval |
| --- | ---: | ---: |
| Global nulls, 3 and 12 comparisons, and both partial nulls | 0 each | 0–0.02056% each |
| All 3 effects detected | 6,675 | 19.699%–21.054% |
| All 12 effects detected | 2,107 | 6.026%–6.852% |
| Equal-and-opposite regime drift, zero unconditional average | 30,643 crossings | 93.092%–93.922% |

The conditional-null rows met the declared synthetic size criterion. Neither power row met the 80% criterion, and the reversal demonstrates the failure of interpreting the conditional test as a test of a full-calendar unconditional mean. The proposal is scientifically inconclusive for release. The archive retains all 21 prescribed rows, including each look and failed criterion. Intervals are Bonferroni-simultaneous exact binomial intervals over those rows. They describe simulation precision only. The hypotheses are unverified for market data. [Frozen plan](PAPER_PILOT_CALIBRATION_PLAN_V1.md) · [All results](PAPER_PILOT_CALIBRATION_RESULTS_V1.json)

Before any new confirmatory enrollment, independently verify the original-vintage data, a fixed post-cost bound, conditional null meaning, dependence, market stability and practical power over untouched data. Preregister the family and all looks before outcomes, commit every attempt and missed comparison, and preserve cash/incumbent baselines under a common marked calendar. Halt the proposed study as inconclusive on unmeasured dates, policy changes or a regime/assumption breach. The exploratory benchmark describes overlaps and compares against fixed baselines. It grants no additional independent looks and supplies no activation evidence.

```sh
PYTHONPATH=. OPENBLAS_NUM_THREADS=1 python handoffs/paper_pilot_calibration_v1.py NEW_RESULTS.json
python offline_suite.py test_paper_pilot_calibration
python -m development_benchmark --ledger /private/research.sqlite \
  --plan /private/PLAN.json --rows /private/SESSION_RECEIPTS.jsonl --out /private/NEW_REPORT.json
```

Use a private admitted research ledger, an authorized untouched evaluation partition and recorded development/holdout exclusions. The benchmark plan pins the original archive, normalized receipt bytes, full feature lineage, models, schedule, matched neutral/history/previous/rule baselines and the costs grid. For quote-based economic claims preserve bid, ask, depth where available, attributable fees, original source and policy IDs and the independent matched marked replay. Minute OHLCV cannot witness executable quotes or fills. Preserve wall-clock original receipt evidence for features and labels, without backdating a download. [Locked benchmark plan and receipt schema](V2_1_VALIDATION.md#operator-benchmark-on-newly-approved-data)

## Authority and acceptance inventory

The paper-pilot coordination starting head `b030db7aef565021b425d8093b5faf5c4ec605e2` declares separate collector, supervisor, learning, scientific and installed runtime ownership. The public Alpaca documentation referenced there does not establish first-partial native protection and sibling safety for the dedicated account. No broker credentials or live operations were used. Confirm the exact account, instrument increments, protected fills from first partial through loss of connectivity, caps, recovery and operator authorization before any independent venue enablement decision. [Paper-pilot contract](https://github.com/asadtft789-netizen/pc_ai_trading/blob/b030db7aef565021b425d8093b5faf5c4ec605e2/coordination/PAPER_PILOT_V1.md)

On the exact starting pin, the legacy authenticated receiver accepted an estimated fee as a measured fee and assigned a synthetic $0.040 gross close to the exit's conflicting scope. The historic test signs an explicitly synthetic payload and has no broker activity. The dedicated pilot reader must validate upstream source attribution, per-lot scope, exact fees and observation identity before closing an episode. Reproduce the baseline behavior with `PYTHONPATH=. python handoffs/paper_pilot_legacy_learning_probe.py`. Exit 1 records the legacy behavior. This is separate from the passing application tests and is not a new finding against an unreviewed owner branch.
