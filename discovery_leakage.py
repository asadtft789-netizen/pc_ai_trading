"""Independent tests of an as-of evaluator against a declared source calendar."""
from dataclasses import dataclass, replace
import math


@dataclass(frozen=True, order=True)
class Slot:
    source: str
    start: int
    end: int

    def __post_init__(self):
        if (not isinstance(self.source, str) or not self.source
                or type(self.start) is not int or type(self.end) is not int or self.start >= self.end):
            raise ValueError("invalid source interval")


@dataclass(frozen=True)
class Observation:
    slot: Slot
    available: int
    value: float

    def __post_init__(self):
        if (type(self.available) is not int or self.available < self.slot.end
                or type(self.value) not in (int, float) or not math.isfinite(self.value)):
            raise ValueError("invalid observation or premature availability")


def check_as_of(evaluate, *, tape, calendar, required, cut, expected):
    """Check exact known output, gap handling and invariance to withheld receipts.

    The caller supplies required slots and the expected value from a separate
    calculation. The producer receives a tape and a single decision cutoff.
    A missing declared dependency must produce None.
    """
    calendar, required = set(calendar), set(required)
    tape = tuple(tape)
    by_slot = {row.slot: row for row in tape}
    if (type(cut) is not int or not required or not required <= calendar
            or len(tape) != len(by_slot) or not by_slot.keys() <= calendar
            or any(slot.end > cut for slot in required)):
        raise ValueError("off-calendar, repeated or forward-dated feature dependency")
    visible = tuple(row for row in tape if row.available <= cut)
    ready = required <= {row.slot for row in visible}
    if ready != (expected is not None):
        raise ValueError("independent expectation does not match declared availability")
    if expected is not None and not math.isfinite(expected):
        raise ValueError("independent expectation must be finite")

    def check(rows, wanted, name):
        actual = evaluate(rows, cut)
        if wanted is None:
            if actual is None:
                return
        elif (actual is not None and not isinstance(actual, bool)
                and math.isclose(actual, wanted, rel_tol=1e-12, abs_tol=1e-12)):
            return
        raise ValueError(f"feature failed {name}")

    check(tape, expected, "independent value")
    check(visible, expected, "physical prefix")
    check(tuple(replace(row, value=-(abs(row.value) % 1000 + 1_000_000))
                if row.available > cut else row for row in tape), expected, "unavailable value mutation")
    check(tuple(reversed(tape)), expected, "input ordering")
    for slot in sorted(required):
        check(tuple(row for row in tape if row.slot != slot), None, "required interval removal")
