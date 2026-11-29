# V2 exploratory feature discovery

Agent 1 owns the V2 expression evaluator, the point-in-time development panel, and the discovery worker. Agents 2 and 3 can review this interface before using the output. V2 artifacts have their own version and remain exploratory. The existing forecast, campaign, and activation paths continue to use their frozen definitions.

- `feature_expression.Expression.from_dict` validates a versioned mathematical expression. Its canonical definition, identity, units and history requirements can be serialized independently of scores.
- `feature_discovery_panel.freeze_panel` reads the existing observation and protection ledger. It freezes approved instruments, schedules, receipt cutoffs, input facts and split boundaries before search. The feature evaluator consumes completed observations, with explicit clocks and missingness.
- `feature_discovery.advance_search` uses the existing development job ledger, worker fence and shared daily budget. Each new variation takes one slot.
- `feature_discovery.export_feature` exposes the frozen expression, threshold rule, provenance, readiness and reproducible values. Agents 2 and 3 should treat the version and source digest as part of the definition. Agent 4 can compare an independent replay against the exports. A V2 artifact carries no routing or order authority.
