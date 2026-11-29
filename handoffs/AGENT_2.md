# Agent 2 · Execution safety

Base `e955019`. The pinned offline baseline passed 104 tests. This branch exercises two independent authorization passes, immutable execution terms, account and instrument pins, capped entries, durable transitions, host-scoped supervisor fencing, and reconcile-by-client-ID recovery. The production Alpaca transport is GET-only. The fake transport models atomic protection and reduce-only exits. Fake fills and cancellation races exercise partial ownership and protection continuity.

Preserve the F16 hold. Integration requires the Agent 4 certificate interface and Agent 1 canonical marked accounting. The local risk consumer checks fresh receipts against the account, ledger identity and confirmed fills and carries forward loss and drawdown halts. Agent 5 service-level isolation and recovery verification are release gates.

## Recovery and release evidence

Preserve original order identities on lost responses, verify terminal state against cumulative quantities and immutable fill evidence, and restore ledgers only after comparing the host fence registry and account state. Verify dedicated paper account and asset identifiers, the fractional limit profile at the $1 cap, quantity and price increments, protection from first partial fill, native stop and target behavior during process and connectivity loss, atomic reduction and sibling cancellation, cancel/fill races and complete order and fill history. Run these as separate authorized account capability checks before writer release. This branch uses disposable databases and fake brokers.
