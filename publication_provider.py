"""Synthetic provider boundary. No I/O, network access or credentials."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Publication:
    scope: str
    channel: str
    key: str
    copy: dict

    @property
    def receipt(self):
        return f"{self.scope}/{self.channel}/{self.key}"


class ProviderFailure(Exception):
    """The local provider could not produce a receipt."""


def deliver(publication, behavior):
    """Return a local receipt or refuse. The caller owns durable recording."""
    if behavior == "refuse":
        return None
    if behavior != "accept":
        raise ProviderFailure("Local test provider failed")
    return publication.receipt
