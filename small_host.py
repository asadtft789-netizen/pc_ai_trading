"""Host and cgroup capacity checks for the low-priority parallel research lab."""
from pathlib import Path
import os
import shutil
import time

from research_admission import MemoryAdmission, available_mib

MIB = 1024**2


def cgroup_spare_mib(proc=Path("/proc/self/cgroup"), mount=Path("/sys/fs/cgroup")):
    """Use the smallest finite ancestor limit, independently of OS availability."""
    try:
        group = next(line[3:] for line in proc.read_text().splitlines() if line.startswith("0::"))
    except (OSError, StopIteration):
        return None
    current = mount / group.lstrip("/")
    candidates = []
    for directory in (current, *current.parents):
        if directory != mount and mount not in directory.parents:
            continue
        try:
            cap = (directory / "memory.max").read_text().strip()
            if cap != "max":
                use = int((directory / "memory.current").read_text())
                candidates.append(max(0, int(cap) - use) / MIB)
        except (OSError, ValueError):
            continue
    return min(candidates, default=None)


class AdmissionPaused(RuntimeError):
    pass


class LabAdmission(MemoryAdmission):
    def __init__(self, path, root, storage_ok, *, small):
        super().__init__(path)
        self.root = root
        self.storage_ok = storage_ok
        self.small = small
        self.reason = None

    def disk_ok(self):
        return self.storage_ok() and shutil.disk_usage(self.root).free >= 1 << 30

    def eligible(self):
        memory_ok = self.sample(available_mib(), time.monotonic())
        spare = cgroup_spare_mib()
        self.reason = None
        if not memory_ok:
            self.reason = "host_memory_reserve"
        elif spare is not None and spare < 64:
            self.reason = "cgroup_memory_reserve"
        elif not self.disk_ok():
            self.reason = "disk_or_store_limit"
        elif self.small and os.getloadavg()[0] >= (os.cpu_count() or 1):
            self.reason = "host_cpu_busy"
        return self.reason is None
