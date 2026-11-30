# PAPER_EXPERIMENTAL_V1 authorization

On 2026-11-30 the project owner authorized a separate Alpaca paper profile with software-managed exits. The authorization accepts temporary uncovered partial fills and periods without executable protection during process, network or broker outages. Label protection as software-managed and report unresolved exposure explicitly. A software stop never counts as confirmed broker protection. The strict execution profile retains its native first-partial and sibling safety requirements.

This authorization covers a dedicated verified paper account and only `https://paper-api.alpaca.markets`. Keep the $10 allocation, $1 entry and position caps, $0.50 UTC daily loss latch, persistent 10% drawdown halt, long-only ownership, single position slot and AAPL/MSFT/NVDA/TSLA universe. Use quantity-based DAY limit buys. A candidate that cannot meet the venue minimum on its verified quantity and price grid within the canonical limits abstains. Market sell is a regular-session reduction of confirmed owned quantity. Paper orders and outcomes carry no certification or predictive credit. Keep F16 active and the protocol allowlist empty.

The experimental profile defaults off. A root-controlled installed qualification for the exact release, account and admitted recovery attempt and a separate supervisor-only session permit are required. The permit freezes the strategy, source, instrument IDs, risk policy, writer and recovery generations, regular session, window, expiry and one entry attempt. Explicit revocation, file absence, expiry or a successor generation stops new entries. When ownership and the original permit lineage are confirmed, the supervisor may cancel a remaining buy or reduce that owned exposure while draining. No replacement, fallback order, or blind retry is authorized. Unknown acknowledgements remain pending on their original client IDs. The installed collector identity and the authority publishing verified feature receipts are separate from research and from credentials custody.

Agent 5 is the sole Oracle operator. Keep unresolved legacy writer ownership and any unexplained broker inventory outside this authorization. Require actual installed account, data, sizing, custody, single-writer and recovery evidence and Agent 4's independent review before qualification. Run development and CI with fake brokers and disposable state.

## Authority artifacts

Install root-owned files under `/etc/phoenix/experimental-paper` (directory `0750` with group `phoenix-supervisor`, files `0640` with the same group). All parents must be root-controlled. Use separately retained SHA-256 pins for the original bytes. The standard supervisor unit defaults to strict GET-only; select `PHOENIX_EXECUTION_PROFILE=PAPER_EXPERIMENTAL_V1` only in the installed supervisor's root-controlled configuration after qualification. The installed writer requires the exact release path and effective service UID, the admitted v3 SQLite files and live recovery lease, the account-scoped ledger fence, and fresh evidence at the broker request boundary. A permit or flag alone grants no dispatch authority.

| Artifact | Required fields |
| --- | --- |
| `qualification.json` | `version=phoenix-experimental-paper-qualification/v1`, full `revision`, SHA-256 of dedicated `account` ID, `risk` policy ID, v3 `attempt`, `recovery_generation`, `terminal_pin`, `collector`, `instruments`, and `evidence`. |
| `collector` | `source` as the reviewed IEX or SIP source identifier, 32-hex journal `generation`, `uid` of the separate installed `phoenix-md` account. The four-symbol quote cohort must be fresh for entry. |
| `instruments` | Map of authorized symbols to pinned `asset`, and actual venue `minimum`, `quantity_step`, and `price_step` as Decimal strings. Verify the eligible DAY fractional limit buy and market reduction profiles on the approved account. |
| `evidence` | Distinct retained digests named `account`, `data`, `sizing`, `legacy_handover`, `installed_runtime`, `recovery`, `independent_review`, `review_signers` and `review_signature`. Keep the original evidence under separate custody. |
| `independent-review.json` | Exactly `profile`, `revision`, `reviewer` (`Agent 4`), and `decision` (`pass` after review). `independent-review.sig` is the detached OpenSSH signature in namespace `phoenix-experimental-paper`. `review-signers` contains the independently authenticated public key under principal `phoenix-agent-4`. Agent 4 retains the signing key. |
| `permit.json` | `profile`, raw `qualification` digest, `revision`, `account`, `risk`, reviewed Boolean `spec`, `strategy` as the project's canonical digest of that spec, sorted unique `symbols`, `collector`, `ledger` identity, current `writer_generation`, `recovery_generation`, `session` as an XNYS date, and offset-aware `starts_at`, `ends_at` and `expires_at` within that regular session. |
| `feature-<SYMBOL>.json` | Independent feature verifier's `permit` digest, `symbol`, `source`, `generation`, canonical feature `version`, `original` digest, `interval_start`, `interval_end`, `published_at`, `decided_at`, positive Decimal `atr`, and complete Boolean `flags`. Derive the decision in the supervisor with the frozen evaluator. Preserve the original source and feature receipt bytes. |
| `revocations.json` | `{"profile":"PAPER_EXPERIMENTAL_V1","permits":["<canonical permit digest>"]}`. The supervisor retains revocations durably once observed. An optional root-controlled `revoked` marker immediately holds all entries on its next authority check. Retain the revocation inventory and the marker until the account is reconciled and the operator authorizes its clearance. |

A permit is consumed when a durable buy reservation commits. A session remains spent after cancellation or refusal following reservation. A restart changes writer generation, so an old permit cannot authorize another entry. Confirm a market exit from broker activities and cumulative quantities, independently of the send or acknowledgement. The supervisor cancels an entry remainder and reconciles before sizing a reduction. A DAY sell is limited to the confirmed owned lot. An unconfirmed cost blocks further entries. Venue restrictions can prevent closing a tiny partial, and stale state or unavailable order lookup can prevent either cancellation or reduction. The dashboard reports potential exposure and software management and always leaves broker-confirmed protection false for the experimental profile.

## Operator sequence

Agent 5 performs the installed steps after separate verification. Use current independent broker and legacy-owner evidence, effective UID/egress and source checks, a cap-safe venue profile, an approved terminal and schema inventory, and Agent 4's signed exact-revision review. Preserve historical records and protect any existing position through the maintenance boundary. Start with the existing inspector and disposable Ubuntu instructions. [Runtime owner handoff](../handoffs/ORACLE_PAPER_RUNTIME_V1.md) · [Observation and lab handoff](../deploy/phoenix/FINAL_RUNTIME_HANDOVER.md)

Run the following only on an approved, stopped managed fixture or later approved maintenance window. The v3 seal commands in the [archive procedure](../deploy/phoenix/MANAGED_RECOVERY_V3.md) produce `terminal` and its separately retained `terminal_pin`. Preserve the original canonical stores. Independently review a compatibility JSON containing exactly `attempt`, `revision`, `rollback_revision`, `forward` and `rollback`. Both schema maps contain all six store fingerprints, as derived for the exact forward and rollback releases. Pin that file independently. A matching older archive or an isolated restore still lacks installed authority.

~~~bash
release="/opt/phoenix/releases/${PHOENIX_APPROVED_SHA:?Use the reviewed release}"
py="$release/venv/bin/python"
cd "$release"
"$py" -m pip check
args=(--control "$control")
stores=("$supervisor" "$research" "$registry" "$collector")
authority=("$inbox" "$terminal" "$compatibility" --pin "$terminal_pin" --compatibility-pin "$compatibility_pin")
sudo "$py" -m managed_recovery "${args[@]}" prepare-surviving "${stores[@]}" "${authority[@]}"
sudo systemd-run --wait --collect --pipe --uid=phoenix-supervisor --gid=phoenix-supervisor \
  --property="EnvironmentFile=/etc/phoenix/supervisor.env" --property="WorkingDirectory=$release" \
  "$py" -m recovery_cutover "${args[@]}" advance-fence "$supervisor"
sudo "$py" -m managed_recovery "${args[@]}" finish-surviving "${stores[@]}" "${authority[@]}"
~~~

The current installed v3 procedure compares the surviving original files and advance receipt. It leaves isolated replacement restores unadmitted. Rehearse independently authenticated off-host restore and compatible rollback under Agent 5. The v2 archive contract refuses experimental authority. Use a reviewed stopped v3 terminal capture for the six-store evidence and retain all original approval, feature, quote, confirmation and revocation dependencies. Keep managed replay disabled.

The independently authenticated reviewer can sign the exact approved release JSON on their own trusted system.

~~~bash
ssh-keygen -Y sign -f "$INDEPENDENT_REVIEW_SIGNING_KEY" \
  -n phoenix-experimental-paper independent-review.json
~~~

Provision the detached signature as `independent-review.sig` and independently identified public allowed-signers file as `review-signers`. The diagnostic CLI below prints the risk/account binding and current writer fence as a private record without making a broker request. Start the exact staged supervisor under the admitted lease and review its account and generation before publishing a session permit. If the supervisor starts with no permit, entries remain suspended. Keep the old writer retired and independently verified. Keep broker credentials private.

~~~bash
sudo systemd-run --wait --collect --pipe --uid=phoenix-supervisor --gid=phoenix-supervisor \
  --property="EnvironmentFile=/etc/phoenix/supervisor.env" --property="WorkingDirectory=$release" \
  --setenv="PHOENIX_SUPERVISOR_DB=$supervisor" --setenv="PHOENIX_RESEARCH_DB=$research" \
  "$py" -m experimental_paper_authority bindings
sudo systemctl status phoenix-supervise.service
~~~

To suspend entries while an experimental position may remain, publish the root-only kill switch and the permit's durable revocation entry. Continue reconciled observation and draining under the authorized supervisor. During an outage use the separately authorized operator reconciliation procedure. Record the uncovered interval and any unresolved order, exposure or fee. Verify flat positions and settled orders before stopping, replacing or rolling back the writer.

For the qualified managed service, Agent 5 can provision the authority directory as follows. Keep the ordinary supervisor unit as the sole active writer. Restrict credentials, signing artifacts and data permissions to their approved roles.

~~~bash
sudo install -d -o root -g phoenix-supervisor -m 0750 /etc/phoenix/experimental-paper
# After independently verifying every original artifact, install each private input from the operator store.
sudo install -o root -g phoenix-supervisor -m 0640 "$verified_qualification" \
  /etc/phoenix/experimental-paper/qualification.json
~~~

The reviewed supervisor drop-in can set the profile and the collector's read-only group. The qualification artifacts and exact release must already be in place. Keep `permit.json` absent during the initial read-only tick and installed checks.

~~~ini
[Service]
Environment=PHOENIX_EXECUTION_PROFILE=PAPER_EXPERIMENTAL_V1
SupplementaryGroups=phoenix-md-read
~~~

Run `systemctl cat phoenix-supervise.service`, verify the effective release, identity and group boundary, and complete the installed startup and recovery checks before publishing the permit. Collect original broker activities and approved sources privately. The static CI layout fixture exercises file permission denial for research, the collector and the supervisor's ability to change the permit. Actual installed enforcement requires Agent 5's evidence.

Qualification on this branch is software-only. The profile remains disabled by default. Its installed gate requires Agent 4's independently signed disposition, a verified dedicated account and a cap-safe venue profile, an independently verified quote and feature source, a retired legacy writer and a qualified v3 recovery boundary. Keep the profile observed and held until these requirements are met.
