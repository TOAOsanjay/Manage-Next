"""Pure synthetic executor observations; no commands, files, network or dispatch."""

CASES = ("job-ready", "job-stale", "job-unavailable")


def observe_executor(case):
    """Return the bounded executor status and adapter-private diagnostic metadata."""
    status = {"job-ready": "ready", "job-stale": "stale", "job-unavailable": "unavailable"}[case]
    return {
        "status": status,
        "last_seen": "synthetic",
        "diagnostics": {"fixture": case, "adapter": "local-test"},
    }
