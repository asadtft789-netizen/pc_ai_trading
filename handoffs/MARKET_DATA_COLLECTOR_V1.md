# Phoenix market-data collector v1

The owner branch `phoenix/market-data-collector-v1` starts at `9511f148d285688cbd83520fd11d71615fcd4f4c` and targets `phoenix/paper-pilot-integration-v1`. Run `git rev-parse HEAD` to capture the exact reviewed owner revision. The 463-test baseline and its exact hosted run are recorded in [PR #17](https://github.com/asadtft789-netizen/pc_ai_trading/pull/17) and [GitHub Actions](https://github.com/asadtft789-netizen/pc_ai_trading/actions/runs/46263972088). Agent 2 owns supervisor admission. Agent 4 owns independent source and partition review. Agent 5 owns Oracle identities, installation, egress and off-host custody.

## Feed and interface

- The collector uses TLS-verified HTTPS GETs to `data.alpaca.markets`. Its only routes are `/v2/stocks/bars` with `timeframe=1Min` and `adjustment=raw`, and `/v2/stocks/quotes/latest`. The operator explicitly chooses an existing entitled `iex` or `sip` feed. The source ID includes that choice. There is no implicit fallback. IEX is a limited feed and should never be represented as SIP/NBBO. The basic tier may reject recent SIP bars or live SIP quotes, and even an entitled response can be incomplete or stale. Review the provider's rights, redistribution terms, quotas and instrument coverage first. [Alpaca market data documentation](https://docs.alpaca.markets/docs/about-market-data-api)
- Collection covers AAPL, MSFT, NVDA, TSLA, SPY and QQQ. The last two are contextual equity series. The execution cohort remains the four approved equities, subject to Agent 2's separate gates. Existing crypto research requires its separate approved source. The collector has no crypto, account, order or credential-bearing research route. F16 remains active and the release allowlist is empty.
- The private SQLite journal records raw successful response bytes under SHA-256, the exact origin/path/query, provider request ID if returned, request start, completed local receipt time and HTTP status. A provider request ID can help an independent reviewer verify the request with the provider. REST responses do not expose a per-observation exchange sequence. The journal uses a durable local integer sequence with a random generation and binds each normalized fact to its raw response and JSON row selector. Repeated deliveries retain their distinct request receipts where available and reuse the first observation and acquisition. Errors retain status and request metadata when a complete HTTP status is available. Credentials, unsanitized headers and error bodies are excluded.
- Approved dates publish the existing `phoenix-equity-minute-batch/v1` files to `<inbox>/0000000000000001.json` and successive numbers. The raw timestamp is a minute start, the event is the completed minute end, and both availability and acquisition are the actual local response receipt. Provider availability before download remains unknown. Intake still uses its own later processing timestamp for the hourly aggregate and checks its authoritative development, reserved, consumption and prospective ledger. The externally pinned collector calendar only controls publication. A changed OHLCV fact creates a separate vintage and the existing intake quarantines affected aggregates. A retained earlier vintage is delivered first if a date gains approval before an explicit reconciliation. No historical quote is synthesized from bars.
- `read_publication(inbox, collector_uid, "quotes")` reads the proposed `phoenix-collector-quote-poll/v1` interface for Agent 2. It includes a feed source, collector generation, regular session, `poll_at`, and poll receipt digest. Each available symbol includes exact Decimal-text bid/ask, sizes, exchanges, tape, conditions, event time, original acquisition time, source stream, durable sequence, receipt ID, raw payload digest and normalized value digest. Missing, stale, outside-session, reordered, disputed, invalid-sided and unavailable observations have explicit quality. A transported `observed` value describes local collection. Independent admission, symbol-to-broker-asset binding, writer generation, and current portfolio eligibility are Agent 2's responsibilities. Apply `portfolio_events.quote_ok` at actual consumer time, validate the original and poll receipt clocks, and fail closed on any stale/missing cohort member or unknown quality. Poll quality is contextual. Repeating a source sequence cannot alter frozen `SourceStamp` data or set `entry_ok`. Bind contextual eligibility separately to the evaluated poll and policy.
- Preserve the original nanosecond event string during review. Existing evaluation types use microsecond datetimes, so Agent 2 needs an explicit conservative conversion and the original timestamp alongside any replay mapping. An in-session correction links to its predecessor through `revision_of`. An out-of-session event remains in the raw response with its rejected status and is not assigned an in-session sequence.
- `collector-status.json` uses `phoenix-market-collector-status/v1` and includes the collector generation, lane status, per-symbol missing minutes or quote quality, next retry time, and the most recent catch-up discontinuity where applicable. It is a mutable availability projection. Consumers must treat an old heartbeat or quote as stale after a crash. The private `quote_polls` and `quote_members` tables retain the successful poll membership, order by receipt time, and contemporaneous quality. The live REST snapshot target is five seconds. It can miss updates between polls and gives no tick-completeness guarantee. A bounded bar request can delay the next poll. Prospective replay must measure actual coverage against its declared grid and abstain when insufficient.

## Recovery and bounds

The collector fences both the private journal and the inbox and binds `collector-identity.json` immutably to one journal generation. A new generation needs a separately reviewed inbox and downstream binding. Normal quote attempts are at least five seconds apart per completed request and bar windows at least 60 seconds apart. The collector uses no request threads. Each HTTPS request has a four-second wall deadline and a 256 KiB body cap. Bar retrieval uses at most three pages of at most 200 rows each. Regular XNYS opens and closes include early closes. Forming minutes are excluded, overlapping recent windows catch late data, and a final scan starts after ten minutes to catch revisions. An existing cursor catches up for up to seven calendar days. A longer interruption records the skipped cursor when resuming current collection, and a separately approved one-window reconciliation can retrieve old bars with their real later receipts. Missing minutes are reported and never padded. A completed fetch and its durable outbox commit together. The writer uses an atomic rename and file and directory sync, and verifies identical bytes if publication was interrupted.

Transient failures back off across restarts. Attempts back off from 10 seconds to a five-minute cooldown, and limit responses honor a seconds-valued retry delay. An HTTP 401 or 403 holds that lane across process restarts. Use a successful operator probe with corrected authorized credentials to clear it. A failed paginated window retains received originals but advances no cursor. Bytes above quota and inadequate filesystem headroom prevent new work. The journal cap is 96 MiB, numbered inbox cap is 64 MiB and 12,000 live packets, and required filesystem headroom is 256 MiB. SQLite uses a 2 MiB page cache and bounded pages; rollback and sealed copies require additional space. Original normalized minute evidence is retained in the hot journal. It remains finite under the journal cap and requires a reviewed succession before long-term capacity is exhausted. Archived quote polls and acknowledged inbox artifacts can be reclaimed as described below; the collector never prunes them automatically.

## Agent 5 operator procedure

Run only on the authorized host and only with Agent 5's installed-service approval. Use the reviewed checkout, CPython 3.12 and existing pins. Create a dedicated collector UID with a dedicated credential source, and give research and any approved observation-only supervisor read-only access to the inbox through a shared reader group. The examples assume `phoenix-md` is the dedicated account, `phoenix-md-read` is the existing review-approved reader group and `/srv/phoenix-market-data` is the isolated service root. Keep the checkout and venv outside writable state.

```bash
set -euo pipefail
umask 077
cd -- "${REVIEWED_PHOENIX_CHECKOUT:?}"
test "$(git rev-parse HEAD)" = "${REVIEWED_PHOENIX_SHA:?}"
test -z "$(git status --porcelain)"
"${PINNED_PYTHON:?}" -m pip check
sudo install -d -m 0755 -o root -g root /srv/phoenix-market-data
sudo install -d -m 0700 -o phoenix-md -g phoenix-md /srv/phoenix-market-data/private
sudo install -d -m 2750 -o phoenix-md -g phoenix-md-read /srv/phoenix-market-data/inbox
sudo install -d -m 0755 -o root -g root /srv/phoenix-market-data/policy
```

Have the existing credential custodian provision `/srv/phoenix-market-data/private/alpaca-data.json` with exactly `key_id` and `secret_key`. The file must be a regular file owned by `phoenix-md` with mode `0400` or `0600`. Use the provider's scoped data identity where available. Standard Alpaca API keys can carry account or trading authority. Verify privileges before choosing the credential and use an isolated account and independently enforced outbound filtering whenever the key is broader. Do not reuse a supervisor key or pass either value through a shell command, environment, process arguments, logs, research state or Git. The application uses a fixed data-only GET transport, and Agent 5 must independently restrict the collector identity's egress to the approved DNS resolver and `data.alpaca.markets:443`. Explicitly deny broker and arbitrary egress via a network boundary capable of enforcing the hostname, including on shared IPs. Permit no inbound service.

Use the operator's approved existing entitlement in `APPROVED_ALPACA_FEED`. During an open regular session, choose a recent complete minute with explicit UTC offset in `APPROVED_COMPLETED_MINUTE`. Stop or leave the collector service off for the single-writer probe. This probe sends one bounded bar window and one latest quote snapshot and records their original responses locally. Omit the publication calendar at this step. Exit 2 requires review of the per-lane status. A successful probe checks requested-feed availability once.

```bash
sudo -u phoenix-md -- "${PINNED_PYTHON:?}" -B -m market_data_collector probe \
  --journal /srv/phoenix-market-data/private/collector.sqlite \
  --inbox /srv/phoenix-market-data/inbox \
  --credentials /srv/phoenix-market-data/private/alpaca-data.json \
  --feed "${APPROVED_ALPACA_FEED:?}" --minute "${APPROVED_COMPLETED_MINUTE:?}"
```

Agent 4 supplies the independently held SHA-256 of a root-controlled `/srv/phoenix-market-data/policy/development.json`. Its whole body is a JSON object containing `version` equal to `phoenix-collector-development-dates/v1` and a sorted unique `dates` list of reviewed canonical `YYYY-MM-DD` session dates. Agent 5 installs the existing research reader variables `PHOENIX_EQUITY_INBOX`, `PHOENIX_EQUITY_COLLECTOR_UID` from `id -u phoenix-md`, and `PHOENIX_EQUITY_SOURCE` equal to `alpaca-${APPROVED_ALPACA_FEED}-raw-v1`. Add the reader group to the authorized research service only after its no-credential and no-write checks. Leave the collector calendar absent for capture-only operation. Once the egress and isolation tests pass, use the following as the proposed supervised collector command.

```bash
sudo -u phoenix-md -- "${PINNED_PYTHON:?}" -B -m market_data_collector run \
  --journal /srv/phoenix-market-data/private/collector.sqlite \
  --inbox /srv/phoenix-market-data/inbox \
  --credentials /srv/phoenix-market-data/private/alpaca-data.json \
  --feed "${APPROVED_ALPACA_FEED:?}" \
  --development-calendar /srv/phoenix-market-data/policy/development.json \
  --calendar-sha256 "${INDEPENDENT_CALENDAR_SHA256:?}"
```

The same arguments with `reconcile --minute <completed UTC minute start>` retrieve one historical window of up to 15 minutes with the actual current acquisition clock. Run with the daemon stopped and approved dates available. An older closed session may be incomplete under the current feed, and any permissions, pagination or data gap must remain visible. Capture-only bars already observed are eligible for later publication on reconciliation with a matching reviewed date. Use a separate service unit with systemd `NoNewPrivileges=yes`, a read-only checkout and policy, a limited writable path for the two collector directories, empty capabilities, a measured memory/CPU limit and a non-root service user. Starting hypotheses for the reported host are `MemoryHigh=128M`, `MemoryMax=192M`, `CPUQuota=30%`, and `RestartPreventExitStatus=2`. Confirm co-tenancy on the installed system under Agent 5's authority.

## Independent verification and custody

1. Pin the exact checkout, the two verified market-data routes, feed entitlement and rights, isolated identity, generation, clock synchronization uncertainty and independently approved dates. During a regular session measure quote freshness and minute coverage by symbol and verify at least one actual payload against an independent authorized source or provider request inventory using request ID, interval, prices and volume. Record unavailable IDs and unavailable or disputed sides. A hash or UID authenticates neither the exchange nor the origin of observed market facts.
2. Run the one-shot probe and a short real capture, then stop the collector for a sealed verification copy. Use the existing private capture and custody process for the copy. Independently record the archive's SHA-256, review the retained raw bytes and receipt chronology, compare a sample with provider-side evidence, and replay the extraction using the pinned code. Test group-only read access, inability of research to publish or read the private journal or credential, and denial of broker egress. Keep raw evidence and trusted pins privately with separate custody.
3. Compare contents and counts to the approved research inbox stream. Verify the pending sequence before each restart, confirm that consumed/reserved dates still reject, and measure sustained availability, peak memory, disk and response volume across a normal and an early-close session. Approval applies to the actual sample and scope. It supplies no campaign eligibility, performance or F16 evidence by itself.

```bash
"${PINNED_PYTHON:?}" -B -m sqlite_snapshot backup \
  /srv/phoenix-market-data/private/collector.sqlite "${NEW_PRIVATE_REVIEW_COPY:?}"
"${PINNED_PYTHON:?}" -B -m market_data_collector verify \
  --snapshot "$NEW_PRIVATE_REVIEW_COPY" --sha256 "${INDEPENDENT_ARCHIVE_SHA256:?}"
```

After independently verifying immutable off-host custody, stop the collector and run the optional reclaim below. Give it a verified detached snapshot in a collector-readable private custody directory. Use the last numbered file durably accepted by the actual approved research ledger, confirmed independently by its operator. Use the previous confirmed value or zero if no additional files can be retired. A cutoff must leave at least three hot days. The command checks the archive generation, pinned content and acknowledged prefix, keeps normalized minute history, and never resets the publication or quote sequence. It reuses SQLite free pages.

```bash
sudo -u phoenix-md -- "${PINNED_PYTHON:?}" -B -m market_data_collector reclaim \
  --journal /srv/phoenix-market-data/private/collector.sqlite \
  --inbox /srv/phoenix-market-data/inbox --feed "${APPROVED_ALPACA_FEED:?}" \
  --snapshot "${NEW_PRIVATE_REVIEW_COPY:?}" --sha256 "${INDEPENDENT_ARCHIVE_SHA256:?}" \
  --before "${APPROVED_RETENTION_CUTOFF_UTC:?}" --acknowledged-through "${VERIFIED_INBOX_CURSOR:?}"
```

## Reproduce the software evidence

```bash
python -m pip check
python offline_suite.py test_market_data_collector test_equity_intake \
  test_market_observations test_discovery_closeout
python offline_suite.py
```

The provider-shaped fixtures are synthetic and transport is deterministic. The successful source-to-research path retains original response bytes, performs bounded decoding, publishes the existing inbox format and uses the unchanged research intake. A 150-tick synthetic capture produced 150 polls and 432 normalized minutes from 163 fixture calls. Development-runner peak RSS was 82,936 KiB including fixture imports, and the SQLite journal reached 1,417,216 bytes. This measured fixture took 2.140 seconds and does not measure installed or network behavior.

An early retention fixture advanced its receipt past the verifier's real clock and triggered the chronology refusal. The fixture now uses a completed historical early-close date. A late quote-filter change shadowed the archive pin during verification. Focused tests reproduced the error and the quote cohort now uses a distinct variable. A separate probe reproduced two journals opening one empty inbox. The inbox now has its own writer fence and persistent generation pin. One focused invocation named an absent test module. The corrected command is the one above.

Actual authorized market data, installed identity and network verification, off-host custody, continuous host resource usage and independent reviewer acceptance require operator evidence. No provider or Oracle connection was used in development.
