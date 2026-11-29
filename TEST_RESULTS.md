# Verification record — 2026-11-27
Baseline at 8fb3c7075264ecacc262c0b364c4c3ee374777f3 was tested in a separate detached checkout and a new Windows CPython 3.11 environment. The equivalent of python -m unittest -v test_hourly test_learning_loop ran with external sockets denied. 56 ran in 10.673 seconds, 46 passed, 2 failed and 8 errored. Seven errors followed rejected setup orders, one expected an unearned historical promotion. Failures covered ambiguous submission and autonomous entry. Restored fixtures now reach gated fake dispatch and retain rejection tests.

The development suite command python offline_suite.py ran 100 tests in 21.200 seconds. All passed in the tested Windows environment. It selects all top-level test modules, clears inherited credential variables, sets disposable runtime state and rejects non-loopback Python socket operations. test_new_modules also executes its import-time smoke examples. The suite covers recovery and restore, source revisions, independent clocks and receipts, candidate manifests, exact origin, two-stage authorization, uncertain submissions, process-lock contention, bounded research, campaign statistics and localhost dashboard HTTP. Three statistical block lengths were exercised at 100,000 resamples under fixed synthetic scenarios. These are software checks.

Unrestricted python -m unittest discover -v entered the repository's imported skills tree. It reported 595 tests, 7 failures, 371 errors and 52 skips. These results include third-party tools with independent dependency and invocation requirements. The whole-tree command remains failing. The first isolated top-level run also exposed a subprocess import error after switching to a disposable working directory. Explicit propagation of the repository path fixed it and the writer-lock test then passed.

Local WAL backup/restore is verified using disposable databases and an in-flight transaction. No claim of production backup coverage, Linux resource behavior, paper account protection, delivered alerts, 48-hour endurance, real session completion or trading advantage follows from this suite. CI is configured for pull requests and manual dispatch. Hosted CI execution is unverified.

## Shared portfolio follow-up
The first policy integration run exposed four legacy shadow-campaign regressions (103 tests, three failures and one error). The new target changed the result of an already-frozen fixture. Campaigns now store a policy revision; existing v1 and pre-versioned campaigns retain their old behavior and new production shadow campaigns select v2. A regression exercises the same price path under both versions.

The final command python offline_suite.py ran 104 tests in 25.255 seconds and passed all 104 on Windows. test_portfolio_policy covers one-position competition, missing held marks, the shared capital cap, frozen targets and legacy replay. Historical open prices remain exploratory proxies for quotes.

A genuine local component soak started from the clean detached aa8149a revision on 2026-11-27 at 18:40:54 PKT. Its append-only events.jsonl records process elapsed time and each cycle result. This is an earlier component revision; its cycles cannot certify subsequent portfolio changes or final release readiness.

## Statistical validation branch, 2026-11-28

Debian 13, CPython 3.12.14 and requirements-verified.txt. The common base e955019656e5bf101982bb4f0e5623bed09dd894 reproduced 104/104 with python offline_suite.py in 4.646 seconds. python -m pip check reported no broken requirements. The branch passed 125/125 in 6.977 seconds. The focused command python offline_suite.py test_experiment_validation test_campaign_statistics test_learning_loop passed 51/51 in 3.994 seconds.

python campaign_calibration.py --replicates 256 --family 3 simulated separate null and positive-effect families with 100,000 draws per block length. Under independent daily noise, 3/256 null families had a false rejection. Under AR(1) with rho 0.7, 25/256 did. The 97.5% upper bounds both exceed the campaign budget. Positive shifts yielded 254/256 and 168/256 full-family detections, respectively. These results leave market advantage unestablished. handoffs/AGENT_4.md describes the protocol, test-double evidence, failure found on certificate round-trip, and open integration dependencies.

## Linux WP7 development

At the common commit, the pinned CPython 3.12 environment passed pip check and all 104 offline tests in 7.768 seconds with loopback enabled. The first sandboxed run returned one socket permission error. Archived whole-tree discovery returned 601 tests, 371 errors and 52 skips. The imported MT5 test module replaced the application dashboard name during mixed discovery. The isolated vendored diagnostic returned 538 tests, 368 errors and 52 skips under application dependencies. All Phoenix application tests remain in the separate release suite.

At development revision 8e55bc5, all 111 offline tests passed in 7.594 seconds. The local encrypted-storage drill restored both databases. Unit definitions passed static systemd 257 user-mode parsing with executable stubs and sysusers dry run. Chromium at a Pixel 7 viewport passed layout, health rendering, paper labeling and navigation. Dependency audit and redacted Gitleaks scans passed after six scoped vendored false positives were reviewed.

Integrated smoke at 8e55bc5 reached receipt sequence 1, verified one killed supervisor and fake broker recovery, and restored both databases after 16.21 continuous elapsed seconds. This does not satisfy the 48-hour acceptance gate. No Oracle, private Android route, real systemd runtime, off-host storage or external alert was exercised. See handoffs/AGENT_5.md.

The corrected GitHub Actions run passed the application tests, Ubuntu 24.04 static systemd check, dependency audit and secret scan. [Run 46147266471](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46147266471).

## Combined integration review — 2026-11-29

Pinned inputs: PR #1 c4d76369c6f01a6692564884b9d00cdf5489a1e4, PR #2 276b02b9c187f916dff6be4afdb9732e5abed725, PR #3 6f55c879b3ef05d1d947a8c520e2c87c5da39843 and PR #4 19a5a2737c66cc2ed619a021cd8cbe373fa59db3. Common target remains e955019656e5bf101982bb4f0e5623bed09dd894.

A fresh isolated CPython 3.12.14 environment installed requirements-verified.txt with --only-binary=:all: --no-deps. pip check passed. The first resolved combined tree ran 217 tests in 10.381 seconds and returned failures=37, errors=11. These are unittest failure/error records including subtests, not a count of independent root causes. Repairs addressed the missing observation clock reference, schema-v3 Decimal text consumers, schema fixtures and the research laboratory's explicit frozen exploratory replay model. No safety check was removed.

The affected research run passed 17 tests in 1.177 seconds. A new precision test initially expected an overstrong lesson status; the assertion was corrected to tentative_support for one positive episode. The complete repaired command python offline_suite.py passed all 219 tests in 11.975 seconds with no skips. The full run includes real registry/marked-panel and registry/paired-restore tests, F16 certificate rejection, quote parity, partial fills, late fees, frozen shadow policies and recovery. bash -n on the three deployment scripts, node --check on the combined dashboard JavaScript and git diff --check passed.

First/final run logs and the final targeted log are retained under handoffs/integration_20261129/. Trailing spaces were normalized in the first log; result content is unchanged. The final run preceded only documentation/evidence updates; no application code was changed afterwards for publication. Runtime systemd, rollback, off-host cutover, real 48-hour endurance, independent market evidence and broker protection were not tested here. Oracle was not contacted.

## Final engineering candidate

The assembled commit `798549f26c802aa17de91921f517598260241be3` has the exact reviewed source tree `de225b6a1dafbd21546603ba2d047f4defb001bc`. The pinned Python 3.12.14 run passed all 296 tests in 22.150 seconds. The local environment passed pip check.

Application head `c01303a209bf179a34a31c9b5cd1a597ce25e30f` passed all **331 tests in 27.899 seconds** with no skips. The combined suite uses the actual source lineage, statistical verifier, supervisor, two mailbox implementations, research receiver, and learning sidecar. The end-to-end synthetic case includes a partial fill, later fee confirmation and confirmed cancel remainder. Fault tests exercise failed publication, rolled-back inbox writes, an already-committed inbox without a sender acknowledgment, digest and signature failures, wrong generations and cutover from an older snapshot. Shell and JavaScript syntax checks passed.

A disposable database created by PR #6 at `20eead7` replayed its original frozen campaign on the candidate. The manifest, original budget and receipt rows, comparisons, certificate digests and full experiment ledger matched exactly. An intermediate local test exposed the enrollment ID versus strategy digest mismatch and required the supervisor to persist both identities. The corrected route uses the strategy digest.

The application tests did not qualify installed systemd or actual market and broker behavior. F16 and the empty release allowlist remain effective. The broker HTTP adapter stays GET-only.

The successor-reissue implementation at `fa3b3c322dbd041f906fbf5ea6a9bbfcaba1dbd6` also passed all 331 tests with no skips in 30.199 seconds. The actual successor exporter regenerates an unsettled event from the original durable outbox ID after terminal recovery. The receiver preserves its prior fact application while returning a receipt for the successor binding. The earlier candidate `769c2b3` also passed a 16.14-second integrated component smoke with one verified supervisor fault/restart and learning receipt sequence 1. That smoke carries no elapsed-release credit.

## Final operations integration and engineering closeout

PR #16 at `296c9103d8e40a242a494ad0ca2ec432851bcd5b` fast-forwarded the candidate from `d625c9e040035cbae5b91c040b510f7aa4d69c61`. The hosted [PR #16 run](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46235253655) ran 343 tests in 25.357 seconds with one encrypted-transport skip, and passed Bash and JavaScript syntax, static systemd units, both named-user fixtures, dependency audit and secret scanning. The exact PR #16 source passed the local pinned suite in 30.609 seconds.

Application head `107c146c37bc7f49e2285a331fe6fc21de13d176` adds refusal when systemd needs a daemon reload or a required timer is inactive. All 343 pinned application tests passed locally in 30.839 seconds without skips, including the expanded soak regression. Pip check passed. The pinned dependency audit reported no known vulnerabilities and Gitleaks v8.24.3 found no leaks in the source tree and integration commit range. Local Bash and JavaScript syntax passed. The local static systemd parser could not run because this Debian container has a read-only runtime filesystem and disallows the required socket credential option. Hosted Ubuntu supplies that static check. The lockfile SHA-256 is `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4`.

The PR #12 head is the operator pin. [The engineering acceptance matrix](coordination/FINAL_PHASE.md#final-closeout) distinguishes software evidence, the repaired qualification gap and blocked runtime and statistical gates. The installed runtime, rollback, off-host authority and external release steps remain pending. The first closeout hosted run also skipped the encrypted local fixture because the runner lacked rclone. CI now installs the Ubuntu rclone fixture dependency and records its version. The pinned PR links the resulting hosted run.

## Phoenix V2 portable research

Base `f3de74df13a4bb22f9c2ace0c81e5f6543eda9fd`. The portable source fingerprint for the measurements was `c13313d9fbea9a6fb46e700fb80969c6254104d0a949e5683d67f2a6e4119c51`. CPython 3.12.14 used the unchanged `requirements-verified.txt` pin with SHA-256 `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4`. Pip check passed.

Two sequential, new Linux sessions completed all 13 synthetic ticks, using affinity limited to two CPUs, one numerical-library thread and a 384 MiB address-space limit. The development container cgroup had a 16 GiB memory cap. The table records a single run per profile.

| Measure | Repeated full ingestion | Delta ingestion |
|---|---:|---:|
| Observation rows given to the writer | 17,628 | 1,482 |
| Observation phase CPU seconds | 1.091 | 0.146 |
| Director CPU seconds | 11.777 | 11.409 |
| Learning sidecar CPU seconds | 0.652 | 0.640 |
| Experience consumer CPU seconds | 0.093 | 0.084 |
| Whole-process elapsed seconds | 16.513 | 15.128 |
| Peak worker RSS | 90,152 KiB | 90,064 KiB |
| Final logical SQLite bytes | 3,624,960 | 3,624,960 |
| Retained feature panel bytes | 514,373 | 514,373 |
| Terminal experiment jobs | 90 | 90 |
| Jobs per minute from whole-process wall | 327 | 357 |
| Learning receipts | 84 | 84 |

The committed job IDs, requests, outcomes and evidence identities matched across profiles. Each run recorded 8 supporting, 38 challenging and 44 inconclusive exploratory outcomes. These measurements describe the synthetic worker in isolation. Small-host co-tenancy and production performance remain unverified.

The initial paired export regression found that `sqlite3.Row` values were passed to the tuple-based SQLite integrity verifier. The portable inventory now verifies each store through a read-only SQLite connection with tuple rows. Focused coverage exercised a real killed worker, restart with frozen identities, reserved but unmaterialized proposal continuation, paired export and restore, rejection of a wrong manifest pin or changed sidecar bytes, competing-writer rejection and the read-only loopback projection. See the [portable research procedure](deploy/phoenix/PORTABLE_RESEARCH.md).

The first full run found a dashboard startup race. The readiness announcement preceded the listen socket, and the client could connect too early. The server now announces the OS-assigned loopback port only after binding. The focused suites are `python offline_suite.py test_portable_research test_research_director test_research_resilience`. The complete regression command is `python offline_suite.py`.

Installed synthetic callback runtime is blocked. The available development host was Debian 13 with PID 1 `tail`. No authorized systemd-capable Ubuntu VM was available. The isolated transient-unit procedure is supplied for an approved disposable Ubuntu host. These synthetic ticks earn no elapsed 48-hour installed qualification.

## Phoenix V2 combined candidate

The combined portable restore fixture first rejected the adaptive planner's valid synthetic records. The integration now admits the five exact adaptive record kinds only when their immutable bodies carry synthetic origin. Protected records, unknown kinds and historical records still reject export. The interrupted-worker regression exports and restores the actual adaptive records and resumes the original session. A separate regression interrupts adaptive reservation materialization and verifies that the same slot identities return on restart.

The named V2 replay and learning fixtures include the independent first-admission probes, a resumed canonical tape, separately timed discovery feature receipts, and identical legacy next-open replay results for all five endpoint variants tested. The test commands and simulated measurements are in the [V2 protocol](coordination/V2_EXPERIENCE_CONTRACT.md). The exact combined test and CI runs are linked from [draft PR #17](https://github.com/asadtft789-netizen/pc_ai_trading/pull/17).

## Phoenix V2.1 scheduled experience

The successor applies two source/journal comparisons to protect first learning. A coherent fabricated gain passed the arithmetic probe but failed exact regeneration, including when the detached terminal proof was rewritten. Other fixtures exercised the real research callback from autonomous discovery through verified receipts, a durable latency investigation without a champion, worker contention, the existing UTC budget, source pin mismatch, bars-only rejection and protection added after execution. The independent 40% target-coverage probe now abstains before charging a slot. See the [V2.1 protocol](coordination/V2_1_REPLAY.md) and the pinned candidate results in [PR #17](https://github.com/asadtft789-netizen/pc_ai_trading/pull/17).

## Phoenix V2.1 parallel runtime

Started from `525f9cfb7e2efec5c9cc8faffb88c4d97c4ffeeb` and tested on CPython 3.12.14 with the unchanged `requirements-verified.txt` SHA-256 `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4`. Pip check, JavaScript syntax and the runbook's Bash syntax checks passed.

The complete integrated V2.1 synthetic fixture at solver source fingerprint `040e15103d65289eeccd64eba0341537c177f5dcd8292714192d88c3d58c5815` completed 13 ticks with one-CPU affinity and a 384 MiB address-space ceiling. Process elapsed time was 13.415 seconds, measured research tick CPU was 11.701 seconds, peak worker RSS was 91,036 KiB, and final SQLite storage was 4,689,920 bytes. It recorded 91 terminal experiments and 84 learning receipts. The adaptive database included 55 hypotheses, 91 plans, 91 results and 973 relationship records. The independent-manifest verifier and restore preserved checkpoint, outcomes, learning receipt count and source identity. Debian development cgroup capacity was 16 GiB. The one-CPU/address limit measurement establishes worker performance on that runner. It supplies no Oracle co-tenancy or 256 MiB systemd-cgroup result.

Focused command was `python offline_suite.py test_v21_runtime test_posted_view test_portable_research test_research_resilience`. The tests cover a live WAL and retained copy, credential-free process output, pinned legacy migration, memory pause before work, five-minute recovery, nested cgroup headroom, host CPU admission, projected alerts and restoration. The benchmark first exposed a missing import in the completed-tick signal. It was fixed and the full-tape and archive checks were repeated.

The developer runtime had Debian PID 1 `tail`. Local systemd static parser attempts were blocked by read-only `/run` and sandbox socket restrictions. The hosted workflow checks the parallel unit definitions with executable stubs. Actual installed Ubuntu service/cgroup behavior, legacy reconciliation on Oracle, phone access, independent off-host restore and a genuine elapsed soak require operator evidence. The [V2.1 runbook](deploy/phoenix/V2_1_RUNTIME.md) contains the separate procedures.

## Final runtime closeout

Started at the integrated `2d827d8ece7b35aff657aa4329bef9d15f4091f6`. The baseline scheduler, admission, projection and archive command passed 45 tests. Three focused reproductions then showed that the projection omitted scheduled replay and cross-market discovery, that portable archives rejected typed quarantined diagnostic questions, and that the managed backup published success despite a replay sidecar outside its four-store boundary. The fixes now report blocked or retrying consumers apart from heartbeat, preserve only validated synthetic diagnostic references and refuse incomplete managed backup and terminal authority. Registered replay work also blocks an incomplete terminal seal when the separate sidecar is absent. A fresh, replay-disabled managed set retains the original four-store verified path.

Use `python offline_suite.py test_replay_scheduler test_discovery_scheduler test_v21_replay_admission test_v21_runtime test_posted_view test_legacy_archive test_legacy_research test_portable_research test_recovery_cutover` for focused verification. The diagnostic archive remains independently retained. It grants neither activation nor recovery authority.

Measured on Debian 13 with one-CPU affinity, single numerical threads and 384 MiB address space. The pinned CPython 3.12.14 environment passes pip check and retains the dependency digest `bac17ee34c6144a2e5b63f741ecb12058f3d000f2ddddff67e7a9c98ad1871b4`. The 13-tick portable source fingerprint `5cc475f532da59774711e4a3348d8d1261a3e53c78f594ce1087ebed862d2658` took 12.443 seconds wall, 10.904 seconds of measured research CPU and 91,388 KiB peak RSS. It produced 87 terminal jobs, 84 learning receipts and used 4,608,000 logical SQLite bytes. Three separate scheduler scenarios, including the actual discovery-to-receipt callback and interrupted resume, took 1.921 seconds wall, 1.806 seconds of process CPU and 93,832 KiB peak RSS under the same limits. The development cgroup allowed 16 GiB. The measurements supply no Oracle co-tenancy or actual systemd/cgroup enforcement evidence.

Installed Ubuntu, actual legacy account/host status, Android access, independent off-host restore, fresh data intake and the genuine 48-hour soak remain external. The managed equity adapter and complete replay authority archive remain deployment gates. See the [final runtime handover and checklist](deploy/phoenix/FINAL_RUNTIME_HANDOVER.md).

## Paper pilot observation and learning candidate

The combined application code at `a459decbfd91145ec54fe17228e62139c411a70a` passed 507 application tests without skips on CPython 3.12.14 with 35 verified dependency versions. Local application time was 78.102 seconds; hosted Ubuntu time was 76.350 seconds. The 27 named independent checks and both characterization scripts passed. Hosted static systemd verification, named-user state isolation, disposable private layout checks, dependency audit and Gitleaks passed. Local `pip check`, dependency audit and diff/worktree secret scans passed. Static systemd and root identity checks use the hosted Ubuntu fixture because the development sandbox lacks writable systemd runtime paths and root isolation tooling. [Hosted application and security run](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46270976381)

Independent failing probes were retained and rerun after repairing stale-writer failure mutations, rehashed stale quote labels, contradictory fee labels and duplicate confirmation keys. The preregistered synthetic statistical result reproduced byte for byte. These tests establish fixture behavior. The dedicated account, actual market sources, native first-partial protection, installed recovery and elapsed qualification remain held. See the [current candidate pin and matrix](https://github.com/asadtft789-netizen/pc_ai_trading/pull/30) and [operator handover](handoffs/PAPER_PILOT_INTEGRATION_V1.md).
