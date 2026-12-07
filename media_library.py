"""Local-only library state replayed from the scoped media journal."""

from dataclasses import dataclass, field


GRANTS = {
    "download": "download", "share": "share", "revoke": "revoke",
    "archive": "archive", "restore": "restore", "plan": "plan",
    "unplan": "unplan", "rehearse": "rehearse", "reset": "reset",
}
RECEIVE = {"preview": "receive-preview", "download": "receive-download"}
BULK = ("archive", "restore")
EVENT_FIELDS = {
    "download": {"digest"}, "share": {"recipient", "digest"}, "revoke": {"recipient"},
    "archive": set(), "restore": set(), "plan": set(), "unplan": set(),
    "rehearse": {"result"}, "reset": set(),
}
RESULTS = ("published", "refused", "failed")


@dataclass
class LibraryItem:
    archived: bool = False
    shares: dict = field(default_factory=dict)
    planned: set = field(default_factory=set)
    rehearsals: dict = field(default_factory=dict)
    delivery: dict | None = None

    def transition(self, command, actor, recipient):
        if command == "archive":
            return not self.archived
        if command == "restore":
            return self.archived
        if command == "unplan":
            return actor in self.planned
        if command == "reset":
            return actor in self.rehearsals
        if self.archived:
            return False
        if command == "plan":
            return actor not in self.planned
        if command == "rehearse":
            return actor in self.planned and actor not in self.rehearsals
        if command == "share":
            return recipient not in self.shares
        if command == "revoke":
            return recipient in self.shares
        return True

    def apply(self, command, actor, data):
        recipient = data.get("recipient")
        if not self.transition(command, actor, recipient):
            raise ValueError("Invalid library event sequence")
        if command == "archive":
            self.archived = True
            self.shares.clear()
        elif command == "restore":
            self.archived = False
        elif command == "share":
            self.shares[recipient] = (actor, data["digest"])
        elif command == "revoke":
            del self.shares[recipient]
        elif command == "plan":
            self.planned.add(actor)
        elif command == "unplan":
            self.planned.remove(actor)
        elif command == "rehearse":
            self.rehearsals[actor] = data["result"]
        elif command == "reset":
            del self.rehearsals[actor]
