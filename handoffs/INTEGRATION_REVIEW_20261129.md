# Combined integration review — 2026-11-29

Status: draft software integration preview. Paper observation and offline development only. Real trading remains disabled. The target branch and the four original PRs are unchanged and unmerged. No Oracle, credential retrieval, live provider call or broker operation was performed.

## Exact inputs

| Owner | PR | Head |
|---|---|---|
| Agent 4, statistics | #1 | c4d76369c6f01a6692564884b9d00cdf5489a1e4 |
| Agent 5, infrastructure | #2 | 276b02b9c187f916dff6be4afdb9732e5abed725 |
| Agent 1, portfolio | #3 | 6f55c879b3ef05d1d947a8c520e2c87c5da39843 |
| Agent 3, intelligence | #4 | 19a5a2737c66cc2ed619a021cd8cbe373fa59db3 |

Common target: phoenix/professional-autonomous-v1 at e955019656e5bf101982bb4f0e5623bed09dd894. Agent 3 had included statistics only through 5abd2b7; this preview includes the newer c4d7636 follow-up. No published Agent 2 execution branch was visible in the reviewed Phoenix branch inventory. Do not assume its unpublished work is absent.

## What changed during integration

Manual conflict resolution was required across eight files: BUG_REGISTER.md, research.py, main.py, dashboard/paper_view.py, dashboard/static/app.js, CHANGELOG.md, PROGRESS.md and TEST_RESULTS.md. The bug register conflicted in two merge steps.

- Research implementation identity includes both portfolio replay and statistical registration sources. Persisted decision completion timestamps remain intact.
- research_tick retains research origin/provider injection and the learning-clock injection, with director, experience and campaign expiry calls. Consumer fault isolation is still a separate open task.
- Operational initialization keeps the schema-v3 accounting migration and experiment_store.install in the existing transaction, plus WAL retention for readers.
- Health and metrics use account_metrics(c, meta) inside the existing read-only snapshot. Operational telemetry, F16 status and supervisor routing projection remain separate. Missing routing is unknown. Decimal strings and nulls are preserved.
- Broker observation timestamps use the supervisor clock; an auto-merged call to a removed now import was found by the full combined suite and repaired.
- Episode and drift monetary evidence consumes Decimal text directly; drift does not use SQLite SUM on financial TEXT. The two new regressions exercise partial exits summing to 0.3 and a result just above an 80% degradation boundary. Monetary facts are strings; counts remain numeric.
- The laboratory's existing frozen next-observed-open endpoint explicitly uses the legacy diagnostic and labels it exploratory_legacy_next_open_proxy. It must not be treated as quote-level parity or campaign evidence. A future canonical development endpoint needs a new version and Agent 1/3 coordination; existing registered meanings must not change silently.
- Fixtures use named snapshot columns and expect the current operational schema, while checking restored accounting and experiment tables. Existing F16, safety and negative assertions remain.

## Verification

Fresh CPython 3.12.14 venv; requirements-verified.txt installed with binary wheels and no dependency re-resolution. pip check passed.

| Run | Result |
|---|---|
| First combined offline suite | 217 tests, 10.381 seconds; 37 failure records and 11 error records, including repeated subtests |
| Affected research modules after repairs | 17 passed, 1.177 seconds |
| Final combined offline suite | 219 passed, 11.975 seconds; no skips |
| Shell / JavaScript syntax | Three deployment scripts and dashboard JavaScript passed |
| Git whitespace/conflict check | Passed |

Run python offline_suite.py using the pinned environment. The integrated registry, 30-session marked-panel fixture, paired-restore/holdout/budget and F16 contracts execute without their previous dependency skips. Native and paired restore tests show preservation at the selected snapshot boundary; they do not establish coverage of commits made after that snapshot. The final application run preceded documentation and evidence updates only.

The first log has trailing whitespace normalized; test-result content is unchanged. Logs: [first run](integration_20261129/initial_offline.txt), [final run](integration_20261129/final_offline.txt), [targeted research](integration_20261129/research_targeted.txt).

## Next bounded work, keeping the same five owners

### Agent 1 — producer policy and tape lineage

Review the combined accounting/replay contract. Resolve actual registered risk, execution, cost, code and feature artifacts; verify the runtime ExecutionPolicy against those artifacts before recording a session. Persist immutable per-session input segment identities and verify every previously sealed segment when extending a tape prefix. Add negative cases for changing an old quote/decision and for running a different risk/cost policy under the same manifest. Design a read-only collector against fake fixtures first; no new provider access or live collection in this task. Keep independent replay a distinct verification responsibility.

### Agent 2 — authorization is the next execution dependency

Recover any existing work first. Implement the supervisor-owned authorization boundary defined in handoffs/INFRASTRUCTURE_INTEGRATION.md. Research and dashboard identities must not write or replace routing, risk, order/fill, ownership or consumption-fence storage, including its parent directory/WAL/SHM. Use a narrow proposal/evidence input interface. Build the same-transaction fenced routing compare-and-swap and certificate replay protection; preserve F16 at the final write boundary. Test stale generations, duplicate certificates, a process crash and unauthorized UID writes with disposable stores and fake brokers. Do not enable or implement a released network broker writer as a shortcut. Publish store/path/schema/projection/backup contracts for Agent 5.

### Agent 3 — research availability and consumer isolation

Review the Decimal and exploratory replay integration fixes. Reproduce an allowed development panel spanning both sides of a reserved interior session. Fix the research dead end without reading the protected session, filling excluded bars or weakening genuine gap detection; preserve feature warm-up and regime boundaries. Add fault injection around campaign expiry, experience and director work. Recoverable consumer failures should have separate status/checkpoints; shared ledger corruption must still stop unsafe processing. Do not add new strategy families or billable model providers during this milestone.

### Agent 4 — independently challenge integration contracts

Review the producer lineage checks and authorization predicate/transaction boundary as those interfaces land. Define the immutable statistical event coverage and anti-rollback requirements used by Agent 5; a watermark solely inside an old backup proves no completeness beyond that backup. Check consumed holdouts, all budget charges, decisions, certificates and replay fences. Continue to reject issuance and consumption under F16; no protocol is newly released. No further broad power simulations are required for this integration milestone.

### Agent 5 — recovery cutover and installation wiring

Implement a restore-cutover gate with the Agent 4 ledger contract and Agent 2 authoritative store. Test a valid snapshot followed by additional holdout/budget/activation events, then attempt restoring that older snapshot. Resume protected writes only after authenticated coverage through the last authoritative commit; absent coverage stays closed. Preserve both copies and never silently reset budgets or history. Update backup manifests and compatibility checks for every store after Agent 2's split. Wire actual service ownership and write paths, then run the installed permission probe on a suitable disposable Ubuntu runner when one exists. Keep the documented systemd/rollback/48-hour gates pending until actually exercised.

## Work discipline

Use one common pinned integration review version, preserve existing work, and isolate each continuation branch. Do not overwrite source branches, rebase away reviewed history or change main/the integration target without integration review. Run the affected tests for a coherent patch; let the integration owner run the combined suite after integration. Keep explicit handoffs and commit small verified milestones. No additional agent fan-out or repeated full-plan reconstruction is needed.

## Release boundary

RELEASED_PROTOCOLS remains empty. F16 still blocks statistical promotion. The installed observation layout still shares a writable database. Supervisor activation, authenticated post-snapshot recovery, runtime policy/tape lineage, independent replay, installed systemd enforcement, rollback, off-host restore, delivered alerts, private phone access and the final continuous 48-hour soak remain open. Existing two-session and 21-day paper evaluation gates have not been satisfied by these tests. No profitability or real-market learning advantage is established.
