"""Validate and replay a managed finance journal, also an audit event export."""

from datetime import date, datetime, time, timedelta, timezone
from re import fullmatch

from reporting import _instant, report_date

PREFIX = "finance.ledger."
ID = r"[a-zA-Z0-9_-]{1,128}"
SOURCE = r"[a-z][a-z0-9-]{0,63}"
COMMON = {"scope", "time", "actor", "action", "outcome", "reason"}
POSTING = {"id", "effective", "category", "amount_minor"}
FIELDS = {
    "open": {"anchor", "period_days", "categories", "balance_minor"},
    "manual": POSTING,
    "sync": {"source", "records"},
    "reverse": {"id", "effective", "original"},
    "close": {"period_start"},
}


def matches(value, pattern):
    return isinstance(value, str) and fullmatch(pattern, value) is not None


def text(value):
    return isinstance(value, str) and 0 < len(value) <= 200 and value.isprintable() and value == value.strip()


class Transition(ValueError):
    """A proposed journal event is not applicable to the current state."""


class History:
    def __init__(self, events, scope, categories):
        if not isinstance(events, list):
            raise ValueError("Invalid ledger journal")
        self.scope = scope
        self.categories = categories
        self.anchor = self.days = self.closed_until = self.balance = None
        self.entries = {}
        self.reversed = set()
        self.sources = {}
        self.events = []
        for event in events:
            if not self.append(event) or self.events[-1] is not event:
                raise ValueError("Repeated journal event or synchronization record")

    def append(self, event):
        if not isinstance(event, dict) or not isinstance(action := event.get("action"), str):
            raise ValueError("Invalid journal event")
        kind = action.removeprefix(PREFIX)
        if (kind not in FIELDS or action != PREFIX + kind or event.keys() != COMMON | FIELDS[kind]
                or event["scope"] != self.scope or event["outcome"] != "success"
                or not text(event["actor"]) or not text(event["reason"])):
            raise ValueError("Invalid ledger event or scope")
        recorded = _instant(event["time"])
        if kind == "open":
            anchor = report_date(event["anchor"])
            days = event["period_days"]
            if (type(days) is not int or not 0 < days <= (date.max - anchor).days
                    or type(event["balance_minor"]) is not int or event["categories"] != self.categories):
                raise ValueError("Invalid opening balance or calendar")
            if self.anchor is not None:
                if self._same(self.events[0], event):
                    return False
                raise Transition("already_open")
            self.anchor = self.closed_until = anchor
            self.days = days
            self.balance = event["balance_minor"]
        elif self.anchor is None:
            raise Transition("not_open")
        elif kind == "close":
            start = report_date(event["period_start"])
            if start != self.closed_until:
                if start < self.closed_until and any(self._same(previous, event) for previous in self.events):
                    return False
                raise Transition("wrong_period")
            if (recorded.date() - start).days < self.days:
                raise Transition("period_in_progress")
            self.closed_until = start + timedelta(days=self.days)
        elif kind == "sync":
            if not matches(event["source"], SOURCE) or not isinstance(event["records"], list) or not event["records"]:
                raise ValueError("Invalid synchronization batch")
            additions = {}
            source_keys = set()
            for row in event["records"]:
                if (not isinstance(row, dict) or row.keys() != POSTING | {"record", "digest"}
                        or not matches(row["record"], ID) or not matches(row["digest"], r"[0-9a-f]{64}")):
                    raise ValueError("Invalid synchronization record")
                entry_id, effective = self._posting(row)
                key = event["source"], row["record"]
                if key in source_keys:
                    raise Transition("conflict")
                source_keys.add(key)
                if key in self.sources:
                    if row != self.sources[key]:
                        raise Transition("conflict")
                    continue
                if entry_id in self.entries or entry_id in additions:
                    raise Transition("conflict")
                self._open_period(effective)
                additions[entry_id] = (key, row)
            if not additions:
                return False
            if len(additions) != len(event["records"]):
                # Persist only the new rows, not duplicates from a cumulative package.
                event = {**event, "records": [row for _, row in additions.values()]}
            for entry_id, (key, row) in additions.items():
                self.sources[key] = row
                self.entries[entry_id] = (row["effective"], row["category"], row["amount_minor"], event)
        else:
            entry_id = event["id"]
            if not matches(entry_id, ID):
                raise ValueError("Invalid entry ID")
            if entry_id in self.entries:
                if self._same(self.entries[entry_id][3], event):
                    return False
                raise Transition("conflict")
            if kind == "reverse":
                original = event["original"]
                if not matches(original, ID) or original not in self.entries:
                    raise Transition("original_missing")
                effective, category, amount, previous = self.entries[original]
                if previous["action"] == PREFIX + "reverse" or original in self.reversed:
                    raise Transition("cannot_reverse")
                observed = _instant(event["effective"])
                if observed < _instant(effective):
                    raise Transition("before_original")
                self._open_period(observed)
                self.reversed.add(original)
                amount = -amount
            else:
                _, observed = self._posting(event)
                self._open_period(observed)
                category, amount = event["category"], event["amount_minor"]
            self.entries[entry_id] = (event["effective"], category, amount, event)
        self.events.append(event)
        return True

    @staticmethod
    def _same(previous, event):
        return previous.keys() == event.keys() and all(previous[key] == value for key, value in event.items()
                                                       if key != "time")

    def _posting(self, row):
        if (not matches(row["id"], ID) or not isinstance(row["category"], str)
                or row["category"] not in self.categories or type(row["amount_minor"]) is not int
                or row["amount_minor"] < 0):
            raise ValueError("Invalid posting")
        return row["id"], _instant(row["effective"])

    def _open_period(self, effective):
        if effective.date() < self.closed_until:
            raise Transition("closed_period")

    def closed_entries(self):
        if self.anchor is None:
            raise ValueError("Journal has no opening balance")
        first = datetime.combine(self.anchor, time.min, timezone.utc)
        last = datetime.combine(self.closed_until, time.min, timezone.utc)

        def entries():
            for entry_id, (effective, category, amount, _) in self.entries.items():
                observed = _instant(effective)
                if observed < last:
                    yield entry_id, observed, (effective, category, amount)

        return first, last, entries()
