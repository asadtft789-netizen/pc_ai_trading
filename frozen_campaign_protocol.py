"""Compatibility for reviewed v1 campaign measurement implementations."""
from hashlib import sha256
from inspect import getsource
from pathlib import Path

import campaign_statistics

# The old IDs include the exact original registry and evidence file hashes.
# Only ingress and compatibility wiring changed. The measurement routines are
# checked independently before reusing them, along with the full statistics source.
HISTORICAL_IMPLEMENTATIONS = frozenset((
    "35ac3604b737a14308cbaef9461205b29d1a41d9df556962a1fd9cc887900981",  # 20eead7
    "a69e02133b3c7bc81a258ea0b8d1849d7f5d4f747765b041b9e484722d65a6cd",  # 11c5f85
    "49ccd0dc6af685315894d15c384384200cd01f2d8c981ce0fcf3b08f1b5f76d0",  # d80563b
))
ORIGINAL_RULES = {
    "version": 1, "capital": 10.0, "alpha": 0.05 / 12, "resamples": 100_000,
    "blocks": [3, 5, 10], "allowance_bps": 2, "sessions": 30, "close_grace_seconds": 120,
    "verification_seconds": 86_400, "minimum_neighbor_profit_fraction": .5,
}
MEASUREMENT = {
    "differing_count": "bdfccfa42df5961c767cc485311904f84d23e8c22a80cd2d074c8bc981db5072",
    "_pnl": "aa850b7b355ccb3d670a7aacb665f496a07e2417626d78f86f455ffe15c0b908",
    "_series": "a4ebca411f11b9ef6a40d5f7aaab7bc72298fcade2c959393f58aefa5bb32bb3",
    "_measure": "ac3780d156531804505ed230c811eb35dbc6a69fbea2e98267a36ad16e469a98",
}
STATISTICS = "087d97ce2dd0a4e4c234f4741b62329ed48d1b26548ce607c013640419297f75"


def supports_frozen_measurement(frozen, current, routines):
    if frozen == current:
        return True
    implementation = frozen.get("implementation")
    if implementation not in HISTORICAL_IMPLEMENTATIONS or frozen != {
        **ORIGINAL_RULES, "implementation": implementation
    }:
        return False
    file = Path(__file__).with_name("campaign_statistics.py")
    try:
        return (sha256(file.read_bytes()).hexdigest() == STATISTICS
                and routines.get("paired_result") is campaign_statistics.paired_result
                and routines.get("holm") is campaign_statistics.holm
                and all(sha256(getsource(routines[name]).encode()).hexdigest() == expected
                        for name, expected in MEASUREMENT.items()))
    except (OSError, TypeError, KeyError):
        return False
