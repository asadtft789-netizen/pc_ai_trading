"""Load operator-provisioned directional keys from systemd credentials."""
import json
import os
from pathlib import Path

from execution_transfer import Channel, KINDS

CREDENTIALS = {
    "decision": "decision",
    "execution_fact": "execution-fact",
}


def load_channels():
    directory = Path(os.environ["CREDENTIALS_DIRECTORY"])
    channels = {}
    for kind in KINDS:
        name = CREDENTIALS[kind]
        key = (directory / f"{name}.key").read_bytes()
        settings = json.loads((directory / f"{name}.json").read_bytes())
        if not isinstance(settings, dict) or "key" in settings or "kind" in settings:
            raise ValueError("invalid protected channel binding")
        record = Channel(kind=kind, key=key, **settings)
        record.binding()
        channels[kind] = record
    decision, execution = channels.values()
    if (decision.key == execution.key or decision.source != execution.destination
            or decision.destination != execution.source or decision.account != execution.account
            or decision.owner_generation != execution.owner_generation
            or decision.recovery_generation != execution.recovery_generation):
        raise ValueError("directional credential isolation or channel binding mismatch")
    return channels
