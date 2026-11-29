# Preregistered bounded conditional-mean study

Protocol label `phoenix-shadow-conditional-e-v1`. Freeze this design and the companion source in Git before executing the study. It is a separate off-ledger scientific experiment. F16, the existing 30-session design and its comparisons, 100,000 resamples, block lengths and budget remain held. No market data enter this study.

Use the signed daily matched candidate-minus-control return, after the frozen incremental turnover charge and normalized to a declared bound B. A daily value outside [-B,B], an unusable quote, incomplete matched calendar or policy revision makes the proposed procedure inconclusive. The formal null for each true comparison is the conditional mean of this increment given the full observed family history being nonpositive on every date. A full-calendar unconditional mean null allowing positive conditional regimes is a distinct hypothesis. No clipping, substitution or missing-date compression is allowed.

For normalized inputs in [-1,1], use an equally weighted mixture of exp(lambda times cumulative increment minus n times lambda-squared/2), with fixed lambdas 0.10, 0.25 and 0.50. Conditional Hoeffding's inequality gives a nonnegative supermartingale under the stated null. At sessions 30, 60 and 120, use each comparison's reciprocal running maximum e-value, capped at 1. Apply Holm over the complete frozen family with alpha 0.05/12. Report one crossing at any scheduled look as a campaign event, rather than treating looks as separate campaigns. Both family cross-dependence and time-varying conditional volatility can satisfy this guarantee without independence. The wealth argument assumes the conditional null and support before the first look. It does not make a chosen or revised comparison valid on dates used for selection.

Use 32,768 synthetic families per fixed cell, NumPy PCG64 child streams of seed 2026112941 in the listed order, fixed chunk size 512 and no changes after observing results. For each day and replicate, use a shared independent uniform for 80% of each comparison's draws and an independent uniform otherwise. Each increment is a two-point variable with declared positive probability. Except for the stress case, multiply both outcomes by an amplitude equal to 0.60 before session 61 or 0.85 thereafter, plus 0.15 when the previous shared uniform was below 0.5. The amplitude is predictable from before the current draw.

| Cell | Family | Positive probability | Event measured |
| --- | ---: | --- | --- |
| global3 | 3 | 0.50 all | Any false crossing |
| global12 | 12 | 0.50 all | Any false crossing |
| one_null12 | 12 | 0.50 for first, 0.80 for 11 | Any false crossing |
| mixed12 | 12 | 0.50 for first six, 0.75 for six | Any false crossing |
| power3 | 3 | 0.70 all | All three cross |
| power12 | 12 | 0.70 all | All twelve cross |
| reversal3 | 3 | 0.85 then 0.15 across two equal 60-session halves, constant amplitude 0.80 | Any crossing under the violated conditional null |

For each of the seven cells at all three looks, report counts and simultaneous 95% exact binomial intervals using Bonferroni across 21 rows, or per-tail probability 0.05/(2×21). The interval estimates reflect independent synthetic families inside each cell. Reuse of a family's draws across looks is intentional. A valid-null upper bound at most 0.05/12 would support numerical behavior under the declared conditions. Power-rows use a planning threshold of 0.80 lower bound at session 120. The reversal row demonstrates a failure if one interprets the procedure as a full-calendar unconditional-mean test. It does not enter conditional design acceptance. Publish every cell including failures and inconclusive results.

An approved research benchmark must preregister candidate, incumbent and cash/rule baselines, all comparisons, matched source dates, costs and decision-time feature receipts, development/confirmation separation, the terminal look, actionable effect and regime invalidation rule. Additional search, replacement arms, alternative endpoints and overlapping windows from a preceding search provide no confirmatory repetitions. An independent reviewer must establish practical support, null meaning and power using untouched eligible data before considering the design for real confirmation. Nominal paper risk caps do not themselves prove the daily return bound.
