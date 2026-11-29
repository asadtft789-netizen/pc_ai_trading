"""Reviewed admission-only transition for the frozen learning engines."""

# Pair the exact prior and current source identities. An unrelated future engine
# change cannot inherit this approval.
_TRANSITIONS = {
    'legacy': ('ab02de012503d77519e7750d1107cddc795acdcb2541acd5abd2a377f4e4323e',
               'bbf82c3891dc660e7dc55185e09449c69bbc66452d15d77a48009c0d1b7d4ffc'),
    'quotes': ('0158693dc35c496d0f507ccfecc9e9134f7cb955b0cb126b01f42d6c0d5c6fc1',
               '5b2f8846952b6a615b0ad68bcf0a98ac50d3ca864953cdff0966be1ead96cdad'),
}


def admission_only_transition(engine, frozen, current):
    return _TRANSITIONS.get(engine) == (frozen, current)
