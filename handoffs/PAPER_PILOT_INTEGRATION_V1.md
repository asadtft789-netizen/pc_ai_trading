# Phoenix paper pilot integration v1

Draft [PR #30](https://github.com/asadtft789-netizen/pc_ai_trading/pull/30) targets `phoenix/v2-experience-engine`. The published frozen prior candidate is `9511f148d285688cbd83520fd11d71615fcd4f4c` with 463 application tests. The earlier fallback is `2d827d8ece7b35aff657aa4329bef9d15f4091f6`. Keep both available. The current exact candidate SHA and checks are recorded on PR #30. [Prior hosted verification](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46263972088) · [Ownership and interface contract](../coordination/PAPER_PILOT_V1.md)

| Owner | Pinned contribution |
| --- | --- |
| Agent 1 · Market-data collector | `2d31ebc9b2e70ccc58b596b7f9b12d4930dab3c2` ([PR #33](https://github.com/asadtft789-netizen/pc_ai_trading/pull/33)) |
| Agent 3 · Paper learning | `4fbe94038b2793c5f5e68e684e3604b64df4482d` ([PR #34](https://github.com/asadtft789-netizen/pc_ai_trading/pull/34)) |
| Agent 4 · Independent validation | `de8f97e7beb92fcb38c41d208f2527e58e8f9dd6` ([PR #31](https://github.com/asadtft789-netizen/pc_ai_trading/pull/31)) |
| Agent 5 · Installed runtime | No published `phoenix/oracle-paper-runtime-v1` head at this checkpoint. Start isolated lab work from the retained runtime handover and keep installed paper qualification held. |

## Broker feasibility

| Capability | Disposition and evidence |
| --- | --- |
| Dedicated account and assets | **PASS** for the read-only fixture. The actual account, its inventory, and the pinned tradable, fractionable USD equity instruments are **BLOCKED** pending an authorized observation. The probe denies a foreign account before reading positions, orders or assets. |
| Fixed paper origin and credential handling | **PASS** in wire tests. HTTPS GETs use fixed paths and reject redirects, including same-origin redirects. Ambient proxies are bypassed. The public hold and quote probes carry no credentials. Installed custody and egress still require a distinct supervisor UID and an independent test. |
| Fractional limit entry within the exact $1 cap | **BLOCKED**. The documented minimum starts at $1; DAY fractionals use a nine-decimal quantity grid. At a fixture ask of $100.01 the floor yields $0.99999999000. The next quantity exceeds $1 and the canonical sizer abstains. A notional request supplies no protected limit-entry profile. Verify order-kind, quantity, price increment, minimum, proceeds and fees on the approved account under separate authorization. |
| Protection from first partial fill | **FAIL** for the documented bracket. Child stop and target orders activate after the parent completely fills. A later OCO leaves a gap. Fractional DAY orders can fill partially and the published fractional table lacks FOK. Alpaca's paper simulator explicitly includes partial fills. Local stop logic supplies no coverage during process or network loss. |
| Atomic reduction and sibling cancellation | **FAIL** for the documented guarantee. Alpaca describes the possibility of both bracket exits filling before cancellation. A missing coverage or atomic-reduction guarantee blocks entry even if an account is fractionable. |
| Cancel, replace and lost acknowledgement | **PASS** for fake reconciliation. The broker provides client-ID lookup and cancellation and replacement interfaces; actual account behavior is **BLOCKED** pending approved qualification. A response to a cancel only begins reconciliation. A timeout or unconfirmed lookup retains the original intent and never justifies a second order. Verify completion with cumulative order and fill activity history, including late fills and fee evidence. |

Sources for the capability decisions. [Alpaca equity order types and bracket lifecycle](https://docs.alpaca.markets/us/docs/orders-at-alpaca) · [Fractional minimums and increments](https://docs.alpaca.markets/us/docs/fractional-trading) · [Paper fill assumptions](https://docs.alpaca.markets/us/docs/paper-trading) · [Lookup by client order ID](https://docs.alpaca.markets/us/reference/getorderbyclientorderid) · [Cancel an order](https://docs.alpaca.markets/us/reference/deleteorderbyorderid-1) · [Replace an order](https://docs.alpaca.markets/us/reference/replaceorderforaccount)

Real Alpaca remains GET-only. There is no credential-bearing order transport or development permit consumer in this candidate. A permit cannot overcome this venue incompatibility. F16 stays active and `RELEASED_PROTOCOLS` stays empty. The $10 allocation, $1 entry and position caps, $0.50 daily loss limit, persistent 10% drawdown halt, exclusive position slot and equity allowlist are unchanged. All order tests use fakes and disposable ledgers. No broker request, order, Oracle access or deployment was performed.

## Engineering evidence and external prerequisites

- The supervisor compares reserve-time instrument and limit pins on acknowledgements and subsequent lookups. Wrong, absent or changed identity leaves the send unresolved or the snapshot unknown. A valid lookup can identify the original order without a second send. Partial fills use corroborated cumulative activity and canonical Decimal accounting.
- A former owner cannot commit fills or overwrite the successor's protection/reconciliation state after its generation changes. This includes an error that returns after cutover. A never-dispatched reservation remains for the valid successor to clear. An attempted submission remains unresolved until broker history resolves it.
- The dashboard now displays the dispatch hold and a bounded recent journal with durable dispatch intent, recorded acknowledgement, lookup identity, confirmed fill count and unresolved fee count. A dispatch intent is recorded before transport invocation. Operational protection remains unverified.
- The data collector and research inbox preserve original response bytes and observed arrival times. The separate quote check binds collector UID, feed and generation, validates the actual consumer-time clock and applies the canonical spread/age policy. A pass establishes observation format and freshness. Independent provider corroboration, reviewed source/partition custody, instrument mapping and installed egress remain prerequisites. Minute bars never become quote or fill evidence.
- Independently pinned paper confirmations preserve separate costs, gross and unresolved net, a single dependence group per lot, pending receipts and revocations. Contradictory fee labels and duplicate keys fail before acknowledgement. The actual receiver rejects signed but uncorroborated facts and incompatible lot scope. An approved evidence question can seed a separately verified synthetic replay without gaining predictive credit. [Paper learning handoff](PAPER_LEARNING_V1.md)
- Agent 4's synthetic size/power study reproduced byte for byte. The rejection and power results preserve F16. Genuine untouched market evidence and a pass under a separately qualified protocol are required for statistical promotion. [Independent validation](PAPER_PILOT_VALIDATION_V1.md)
- Preserve private supervisor, research and collector identities. A recovered position or order requires authenticated terminal coverage for committed broker activity, risk latches, pending requests and both sides of the mailboxes. A future pilot-specific permit would have to include issue, consume and revoke receipts under successor writer and recovery generations. Managed replay remains disabled pending the complete review of its separate state.

## Operator procedure

### Offline review

Use an isolated checkout at the exact PR #30 candidate and a clean Python 3.12 environment. Use the lock and retain the outputs in a private evidence directory.

```bash
test "$(git rev-parse HEAD)" = "${PHOENIX_APPROVED_SHA:?Set the exact reviewed PR #30 commit}"
python3.12 -m venv /tmp/phoenix-paper-review-venv
/tmp/phoenix-paper-review-venv/bin/python -m pip install --only-binary=:all: --no-deps -r requirements-verified.txt
/tmp/phoenix-paper-review-venv/bin/python -m pip check
/tmp/phoenix-paper-review-venv/bin/python -m paper_pilot
/tmp/phoenix-paper-review-venv/bin/python offline_suite.py
/tmp/phoenix-paper-review-venv/bin/python offline_suite.py \
  handoffs.paper_pilot_authority_review handoffs.paper_pilot_source_review \
  handoffs.paper_pilot_writer_review handoffs.paper_pilot_learning_review
```

### Approved observation only

Agent 5 and the operator must first approve a dedicated paper account and capture credentials in the isolated supervisor environment. Record the expected account ID and the four `PHOENIX_PAPER_ASSET_ID_<SYMBOL>` values through the trusted configuration process. Use a root-owned mode 0600 environment file. Leave the broker/session writer unavailable. Run the following only for a separate approved observation-only fixture, with its observation supervisor idle so the local lock can be acquired. Do not stop legacy supervision to obtain this read.

```bash
release="/opt/phoenix/releases/${PHOENIX_APPROVED_SHA:?Use the exact staged revision}"
sudo systemd-run --wait --pipe --collect \
  --uid=phoenix-supervisor --gid=phoenix-supervisor \
  --property="WorkingDirectory=$release" \
  --property=EnvironmentFile=/etc/phoenix/supervisor.env \
  --property=ProtectSystem=strict --property=ProtectHome=yes \
  --property=NoNewPrivileges=yes --property=UMask=0077 \
  --property=ReadWritePaths=/var/lib/phoenix/authorization \
  --setenv=PHOENIX_SUPERVISOR_DB=/var/lib/phoenix/authorization/operational.sqlite \
  --setenv=PHOENIX_RESEARCH_DB=/var/lib/phoenix/research/research.sqlite \
  "$release/venv/bin/python" -B -m paper_pilot --observe-account
```

The output has no credential, account ID, asset ID or financial amount. Record it privately with the exact revision, operator, UTC time and independently corroborated account status. Exit 0 and `state=observed` describe availability. `dispatch=blocked` remains required. Any foreign account, restricted status, existing inventory or unavailable state requires operator reconciliation. The probe issues GET only.

For separately approved data collection, follow [Agent 1's collector and sealed-copy procedure](MARKET_DATA_COLLECTOR_V1.md). Verify the independent archive pin, raw market receipts and approved dates. From a group-authorized read-only identity during XNYS hours, check the projection with a separately recorded UID, feed and journal generation.

```bash
python -B -m supervisor_quote_poll \
  --inbox /srv/phoenix-market-data/inbox --uid "${APPROVED_COLLECTOR_UID:?}" \
  --source "${APPROVED_COLLECTOR_SOURCE:?}" --generation "${APPROVED_COLLECTOR_GENERATION:?}"
```

The command can return `observed_fresh` with `authority=observation_only`. It does not round, repair, submit, or synthesize missing quotes. For the existing offline lab, backup and restore rehearsal, private Android dashboard and 48-hour qualification, use the [runtime handover](../deploy/phoenix/FINAL_RUNTIME_HANDOVER.md) with the newly approved exact source. Keep installed supervision, actual venue requests and any subsequent session behind separate operator approval. No procedure in this handoff enables paper dispatch.
