"""Pure synthetic observations; no commands, files, network or worker selection."""

CASES = ("sample-complete", "sample-partial", "sample-unavailable")


def inspect_sample(case):
    """Return the two observations and adapter-private diagnostic metadata."""
    checked = {"sample-complete": 2, "sample-partial": 1, "sample-unavailable": 0}[case]
    return {
        "manifest": "passed" if checked else "unavailable",
        "sample": "passed" if checked == 2 else "unavailable",
        "diagnostics": {"fixture": case, "adapter": "local-test"},
    }
