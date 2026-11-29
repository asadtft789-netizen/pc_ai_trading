"""Lightweight naming contract shared by replay and recovery."""
from pathlib import Path

from learning_loop import digest

VERSION = "phoenix-replay-scheduler/v1"
BATCH = digest([VERSION, "experimental"])


def replay_store_path(path):
    path = Path(path)
    return path.with_name(path.name + ".experience.sqlite")
