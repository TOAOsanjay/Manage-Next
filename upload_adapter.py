"""Pure synthetic resume observations; no commands, files, network or worker selection."""

KINDS = ("sample-resumable", "sample-corrupt")


def resume_upload(kind):
    """Return the synthetic resume outcome and adapter-private diagnostic metadata."""
    outcome = "completed" if kind == "sample-resumable" else "failed"
    return {
        "outcome": outcome,
        "diagnostics": {"fixture": kind, "adapter": "local-test"},
    }
