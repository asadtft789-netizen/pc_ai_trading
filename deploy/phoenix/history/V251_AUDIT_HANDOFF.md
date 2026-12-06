# V2.5.1 review handoff

Review only. The V2.5 release at `5659bafd41476aaf2463baa062ac8d4732597056` failed independent audit and must not be staged. Historical acquisition and campaign execution stay on HOLD. F16, the December campaign, the independent prospective engine, the 10,000-hypothesis limit and the single worker's systemd resource controls remain in force. This release has no trade or promotion authority.

## Engineering checks

1. The bootstrap extracts a fresh directory from the pinned archive. An existing installation must have exactly the same file inventory, bytes, ownership, mode and regular single-link file layout before any installed installer runs. A correct archive marker cannot authorize a partial or altered release.
2. The only provider opener is inside the canonical acquisition gate. It reloads signed site authority, historical HOLD, both retained checkpoint and registry state, original signed acquisition, exact custody path, instrument exposure reservations and the prospective calendar binding before any provider fetch.
3. The signed site declaration must add `retained_checkpoint_directory` and `retained_checkpoint_identity`. Use a separately administered retained filesystem at `/var/lib/phoenix-history-sandbox/independent-checkpoints` with a device distinct from the research state and the old witness. Record its device and inode in the same signed declaration. Operational recovery trusts the authenticated journal on that mount. A database and matching older local witness cannot authorize startup. Reconcile a legacy site using its latest separately retained head before any cutover. Run the existing `verify-restore CANDIDATE LATEST_HEAD` with the head obtained from independent custody. Never bootstrap a new journal from an unverified restore pair. Independent retention must be outside the database and local witness rollback boundary.
4. Witness records are written and fsynced under a temporary filename, then published under their terminal name with an exclusive atomic link. A prepared campaign transaction can recover from an authenticated committed projection or can deterministically replay from its exact prior projection. A different re-execution holds. Legacy torn terminal records and old unprepared intents require adjudication using independently retained evidence.
5. New terminal stops and their learning receipts commit together. A previously stopped campaign missing a receipt can be reconciled from its existing recorded development screens. New registrations refuse to plan against known unreconciled earlier stops. Terminal metadata records the failure cause, finalists and screen attempts. Assessment performance does not enter subsequent priority weights. Receipt recovery never fills missing outcomes.

## Adaptive review

The fixed arm retains the V2.4.2 verdict and four controls. The adaptive arm has its own marked cash gate and compares realized stress P&L against cash, fixed strategy, a same-clock equal-weight BTC/ETH basket funded with the exact adaptive entry dollars, and positive momentum. It compares forecast error separately against the training-only unconditional forecast. The adaptive family includes all nine controls across the frozen finalist budget. A large gain alone leaves the verdict inconclusive when sufficient independent blocks are unavailable.

Recovery removes the most profitable observation from the last 16 settled shadow results. The remaining 15 must have a median and mean of at least 25 net bps and at least 10 positives. The condition must hold on three successive settlements. These consecutive windows are a control rule. They do not constitute independent statistical evidence. The alternate recent-versus-prior median deterioration alert is recorded for diagnosis and cannot authorize entries or select a new policy against consumed assessments.

Adaptive sizes are capped at 4%. The remaining loss room is the more restrictive of the settled drawdown allowance and the $9,800 floor in the 20 and 40 bps accounts. Sizing reserves the modeled loss of a 25% adverse price move plus stressed fees. The size can be smaller than 4% or below the minimum notional, at which point the arm abstains. The 25% sizing assumption and settled 2% halt are finite simulated rules. Gaps, delayed marks and losses outside the modeled shock can overshoot them. An exposed missing settlement remains unresolved.

## Fresh synthetic evidence at 40 bps

Every P&L uses an initial $10,000. Each cell shows net P&L and worst settled drawdown. Exposure is cumulative entry notional for fixed and adaptive respectively. The matched basket uses the same adaptive entry dollars.

| Path and seed | Fixed P&L / drawdown | Adaptive P&L / drawdown | Matched basket P&L / drawdown | Fixed / adaptive exposure | Adaptive abstentions | Adaptive verdict |
|---|---:|---:|---:|---:|---:|---|
| Rising · 381709 | +$2,223.76 / 0.000% | +$2,223.76 / 0.000% | +$2,232.88 / 0.000% | $260,378 / $260,378 | 0 | rejected |
| Stable · 720133 | +$4,065.01 / 0.000% | +$4,065.01 / 0.000% | +$129.91 / 0.063% | $280,268 / $280,268 | 0 | rejected |
| Gradual and rebound · 568327 | +$654.94 / 11.513% | +$1,946.31 / 0.091% | −$67.45 / 1.289% | $244,371 / $155,786 | 232 | inconclusive |
| Sudden reversal · 983119 | −$1,073.22 / 24.218% | +$1,707.91 / 0.608% | +$1.76 / 0.593% | $248,422 / $124,018 | 303 | inconclusive |
| Isolated recovery outlier · 706291 | +$1,951.47 / 0.208% | +$1,756.71 / 0.020% | +$30.64 / 0.472% | $256,261 / $127,261 | 295 | inconclusive |
| Settlement shocks · 470837 | +$3,465.24 / 4.223% | +$3,683.82 / 1.453% | +$47.82 / 0.858% | $271,617 / $265,176 | 19 | rejected |
| Persistent failure · 395921 | −$3,324.59 / 33.246% | −$108.79 / 1.088% | −$97.16 / 0.972% | $193,489 / $6,355 | 572 | inconclusive |

The sudden reversal beat fixed at adjusted p = 0.0110. Its matched-basket comparison returned p = 0.1318 and only 13 weeks supported the unconditional comparison. The latter is below the unchanged 24-week minimum. The gradual path had 16 such weeks. Under stable signals the adaptive and fixed arms tied with p = 1. The rising arm failed despite both portfolios gaining $2,223.76. The adaptive arm passed none of the seven complete verdicts.

There were three measurable resumes across the fresh cases, with zero false recoveries by the five-trade definition. The isolated gain did not produce its own resume. The smaller recent-versus-prior median block flagged the sudden deterioration 40 hours ahead of the actual pause but lagged the pause on the gradual fixture by 37 days. It remains diagnostic. The minimum allocation on the settlement-shock fixture was 218.91 bps. In the separate budget regression, a bigger-than-modeled shock still exceeded the 2% halt.

These synthetic observations do not establish market advantage or resource behavior on Server 2. The research endpoint uses scheduled end times as outcome-availability proxies.

## Reproduce independently

Use the exact review commit and pinned requirements in a disposable checkout. These commands use synthetic inputs and no Oracle or provider access.

```sh
python offline_suite.py test_history_owner_audit test_history_owner_risk test_history_owner test_history_archive
python -m handoffs.v251_fresh_evaluation
python offline_suite.py
```

The regressions reconstruct the audit failure mechanisms from the supplied report. The audit's exact seed generator and per-decision packets were not supplied. The fresh evaluation uses its own seven seeds and generated bars. Read the paired daily means, adjusted p-values, support in calendar weeks, abstentions, exposures, and P&L from its JSONL output. A false recovery is a resume followed by five observed adaptive trades whose combined net return at 40 bps is negative. Report how many resumes have five measurable trades.

Verify the draft's pinned bootstrap and archive digests without running production staging. Observe the negative staging, direct acquisition, stale head, interrupted publication, and terminal-learning regressions before asking for an independent re-audit.
