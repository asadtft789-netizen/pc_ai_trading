"""Keep managed writers fenced for the lifetime of their admitted process."""
import argparse
import os
import sys

from recovery_cutover import CONTROL, admit, open_lease, status
from recovery_admission import require_installed_writer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("research", "supervise", "preflight"))
    args, options = parser.parse_known_args()
    try:
        # The continuation owns this contract. With no installed contract the
        # legacy observation daemon must never fall back to a shared database.
        from role_state import private_state_path
        with open_lease(CONTROL, exclusive=False) as lock:
            gate = status(CONTROL)
            admit(CONTROL, gate.get("generation"))
            path = private_state_path(args.role)
            # Transfer the lease to the actual worker even if the launcher crashes.
            os.set_inheritable(lock.fileno(), True)
            env = {"PAPER_DB": str(path), "PHOENIX_RECOVERY_LEASE_FD": str(lock.fileno()),
                   "PHOENIX_RECOVERY_ATTEMPT": gate["attempt"],
                   "PHOENIX_RECOVERY_GENERATION": str(gate["generation"])}
            os.environ.update(env)
            require_installed_writer(path)
            os.execve(sys.executable, [sys.executable, "-m", "main", args.role, *options],
                      os.environ)
    except (ImportError, OSError, ValueError, KeyError):
        print("Phoenix service admission requires the private-state and verified recovery contracts.",
              file=sys.stderr)
        return 78


if __name__ == "__main__":
    raise SystemExit(main())
