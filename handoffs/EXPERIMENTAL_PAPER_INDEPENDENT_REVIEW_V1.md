# PAPER_EXPERIMENTAL_V1 independent review

**Disposition for `e0f7da1b1ea2acffe45c960cebb9d059e384572c` — FAIL.** Do not issue an exact-revision `pass` disposition or detached approval signature for this candidate. This is a hold on the executable implementation. The owner's authorization for the experimental policy, including software-managed exposure, is already recorded. [Authorization](../coordination/EXPERIMENTAL_PAPER_AUTHORIZATION_V1.md)

## Release-blocking reproductions

All writes in these reproductions were synthetic requests handled by a fake venue. All state was disposable. Six rejection assertions failed across five defects.

| Defect | Actual behavior at the reviewed pin | Acceptance criterion |
| --- | --- | --- |
| Final account risk is ignored | After the `$1` buy was reserved, changing only the final account GET from `$100` equity to `$99.49` still sent the buy. Separately, reducing cash and buying power to `$0.75` still sent the buy. `_account_and_clock` discards current monetary fields. | Enforce refreshed account funding and loss limits at the fenced write boundary. Persist a newly crossed daily or drawdown latch. Preserve the one-attempt debit on refusal. |
| A proven unsent cancel cannot recover | A `.003` partial fill triggered revocation draining. The final account GET failed before any DELETE could be constructed. The local cancel latch prevented every subsequent attempt, even after successful broker reads. | Distinguish known pretransport refusal from uncertain transmission. Reconcile before a permitted original cancel after a known refusal. Never resend after a potentially accepted cancel. |
| A new permit suppresses draining of the old entry | After the original permit expired, a new valid permit for the same account and session suppressed the drain. With a valid mark at the fill time, the real consumer returned `unresolved_open_order` and left the remainder live. | Match the active permit to the originally consumed permit in each retained order or lot. Cancel and reconcile the old remainder before sizing the owned reduction. |
| Compatibility pin checks different bytes | The verifier hashed a legitimate revision `bbbb…`. An atomic file replacement before JSON decoding made `finish-surviving` admit `cccc…` under the old hash. | Parse the exact bounded bytes that were hashed. Apply the same rule to the terminal manifest. |
| Fence advance can write a replacement | `prepare-surviving` verified the originals. Swapping the isolated supervisor copy into the canonical path before `advance-fence` let that copy and the host registry advance. Final admission still detects the replacement, after the durable fence mutation. | Verify the prepared supervisor and registry identities before the maintenance write. Leave generations unchanged if an original was replaced. |

## Other exercised boundaries

The actual writer refused a foreign account during the last account read, and refused expiry during the last open-orders read while retaining the reservation debit across a valid replacement permit. A fake venue accepted a cancel and filled `.002` more before losing the response. Reconciliation sent one `.005` owned reduction, with one DELETE total, and reported software-managed protection, possible exposure and broker protection false. Independently evaluated Boolean features rejected the wrong feed, collector generation, symbol, permit and injected target. OpenSSH rejected altered signed bytes, the wrong principal and a different signature namespace. The disposable key used in that check has no approval authority.

The real v3 commands completed the surviving-store fence advance in the fixture. Under a real shared lease, the installed writer gate accepted the bound original and rejected both an isolated copy and the wrong release. Existing candidate tests also covered the paper destination, redirect refusal, strict and F16 isolation, grid abstention, restart and ambiguous buy results. Installed account and key custody, trusted signer fingerprint provision, actual feed and feature originals, cap-safe fractional entry and reduction, single-writer handoff and v3 terminal custody still require Agent 5's verification. No Oracle or broker connection was made.

## Reproduction

Exact starting tree `de448d868e37f70695043257a89fafd096e92608`. CPython 3.12.14, `requirements-verified.txt` SHA-256 `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4`, and clean `pip check`. Hosted and local application runs passed **526** with zero skips. The required focused suite passed **67** with zero skips. The new probes against that executable revision passed **6** and failed **6**; the failures above are separate from the application count. An early permit-rotation fixture used a quote that preceded its fill and masked the defect by triggering an unrelated missing-mark drain. The published fixture has a valid contemporaneous mark. [Exact hosted run](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46396560729)

```sh
python -m pip check
python offline_suite.py test_experimental_paper test_managed_recovery test_recovery_cutover \
  test_execution_contract test_position_protection test_executor_risk test_supervisor_activation
python offline_suite.py handoffs.experimental_paper_independent_probes
python offline_suite.py
```

The integration branch needs an exact repaired revision and a fresh independent verification before any detached disposition. F16 remains active and `RELEASED_PROTOCOLS` remains empty.
