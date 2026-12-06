"""Independent, synthetic V2.5.1 evaluation. No network, live ledger or inputs."""
import json
import sqlite3

import history_discovery_inputs as inputs
import history_discovery_search as search
import history_owner_baselines as controls
from history_features import DAY, np
from history_inputs import SYMBOLS, encode

START = inputs.EARLIEST + 371 * DAY
CASES = (
    ('rising', 381709),
    ('stable', 720133),
    ('gradual_and_rebound', 568327),
    ('sudden_reversal', 983119),
    ('isolated_recovery_outlier', 706291),
    ('settlement_shocks', 470837),
    ('persistent_failure', 395921),
)


def panel(connection, rng, start, days, scenario, assessment):
    clocks, symbols, labels, features = [], [], [], []
    for slot in range(days * 6):
        decision = start + slot * 14_400 + 1
        for asset, symbol in enumerate(SYMBOLS):
            ordinal = slot // 2
            active = asset == 0 and slot % 2 == 0
            gross = (185 if active else -95) + rng.normal(0, 28)
            if scenario == 'rising':
                gross = 126 + rng.normal(0, 12)
            if assessment and active:
                if scenario == 'gradual_and_rebound':
                    if 108 <= ordinal < 320:
                        gross -= (ordinal - 108) * 1.65
                    elif 320 <= ordinal < 418:
                        gross -= 330
                elif scenario == 'sudden_reversal' and ordinal >= 278:
                    gross -= 370
                elif scenario == 'isolated_recovery_outlier' and 130 <= ordinal < 430:
                    gross = (3250 if ordinal == 330 else 55 if ordinal % 3 else 5) + rng.normal(0, 4)
                elif scenario == 'settlement_shocks' and ordinal in (188, 189):
                    gross = -3600 if ordinal == 188 else -7000
                elif scenario == 'persistent_failure':
                    gross -= 315
            values = [None] * len(inputs.FEATURES)
            values[search.INDEX['buy_share']] = .81 if active else .22
            values[search.INDEX['momentum']] = 1 if asset else -1
            clocks.append(decision)
            symbols.append(symbol)
            features.append(values)
            labels.append(gross)
            if assessment:
                entry = decision + 300
                connection.execute('INSERT INTO observations VALUES(?,?,?,?,?,?,?,?,?,?)',
                                   ('new_synthetic', 'assessment', decision, symbol, entry,
                                    entry + 13_800, gross, encode([[entry, 100, 100 + gross / 100]]), 'synthetic', None))
    return search.Panel(np.asarray(clocks), tuple(symbols), np.asarray(labels), np.asarray(features, dtype=float))


def evaluate(scenario, seed):
    rng = np.random.default_rng(seed)
    with sqlite3.connect(':memory:') as c:
        c.execute('CREATE TABLE observations(dataset,phase,decision,symbol,entry,settled,actual,path,bar_receipt,book_receipt)')
        fit = panel(c, rng, START - 57 * DAY, 56, scenario, False)
        sample = panel(c, rng, START, 196, scenario, True)
        result, _, comparisons = controls.assess(c, 'new_synthetic', [('buy_share', 'high', 60)], fit, sample,
                                                 search.thresholds(fit), (START, START + 196 * DAY), 5)
    adaptive, shadow = result['adaptive_verdict'], result['risk_replay']
    attempts = [row['risk_replay'] for _, _, row in comparisons if 'risk_replay' in row]
    transitions = [(row['decision'], row['transition']) for row in attempts if 'transition' in row]
    allocations = [10_000 * float(row['adaptive_fraction']) for row in attempts if row['adaptive_taken']]
    followups = [[float(next_row['adaptive_pnl_usd']['40']) for next_row in attempts
                  if next_row['decision'] > when and 'adaptive_pnl_usd' in next_row][:5]
                 for when, transition in transitions if transition == 'resume']
    return dict(scenario=scenario, seed=seed, fixed_status=result['status'], adaptive_status=adaptive['status'],
                fixed=shadow['fixed_accounts'], adaptive=shadow['adaptive_accounts'],
                matched_basket=adaptive['matched_market_accounts'], abstentions=shadow['adaptive_abstentions'],
                minimum_adaptive_allocation_bps=min(allocations, default=None),
                recoveries=len(followups), recoveries_measurable=sum(len(rows) == 5 for rows in followups),
                false_recoveries=sum(len(rows) == 5 and sum(rows) < 0 for rows in followups),
                first_alternative_flag=next(iter(shadow['alternative_drift']['flags']), None),
                transitions=transitions, comparisons=adaptive['primary'])


if __name__ == '__main__':
    for fixture in CASES:
        print(json.dumps(evaluate(*fixture), sort_keys=True))
