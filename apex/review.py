from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from heapq import heappush, heappushpop

from .events import Event
from .ledger import Entry
from .reporting import Spend


FLAGGED_VERDICTS = ("WARN", "FAIL")


@dataclass
class ReviewSpend(Spend):
    verdicts: Counter[str] = field(default_factory=Counter)
    flagged_spend: Spend = field(default_factory=Spend)

    def add(self, event: Event) -> None:
        super().add(event)
        verdict = event.get("fibcatch_verdict")
        if verdict:
            self.verdicts[verdict] += 1
        if verdict in FLAGGED_VERDICTS:
            self.flagged_spend.add(event)

    def totals(self) -> dict:
        return {
            "calls": self.calls,
            "priced": self.calls - self.unpriced,
            "estimated": self.estimated,
            "unpriced": self.unpriced,
            "known_nanos": self.amount,
            "failed": self.failed,
            "reviewed": self.verdicts.total(),
            "pass": self.verdicts["PASS"],
            "warn": self.verdicts["WARN"],
            "fail": self.verdicts["FAIL"],
            "flagged_priced": self.flagged_spend.calls - self.flagged_spend.unpriced,
            "flagged_known_nanos": self.flagged_spend.amount,
        }


def _known_change(current: Spend, previous: Spend) -> int | None:
    if current.amount is None or previous.amount is None:
        return None
    return current.nanos - previous.nanos


def _flagged_receipt(entry: Entry) -> dict:
    event = entry.event
    return {
        "sequence": entry.sequence,
        "call_id": event["call_id"],
        "occurred_at": event["occurred_at"],
        "agent": event["agent"],
        "model": event["model"],
        "provider": event["provider"],
        "verdict": event["fibcatch_verdict"],
        "cost_nanos": event["cost_nanos"],
    }


def build_review(entries: list[Entry], end: date) -> dict:
    """Compare two seven-day windows of verified calls by their UTC occurrence dates."""
    if end.toordinal() < 14:
        raise ValueError("The ending date must allow two full seven-day windows.")
    start = end - timedelta(days=6)
    previous_end = start - timedelta(days=1)
    previous_start = previous_end - timedelta(days=6)
    current, previous = ReviewSpend(), ReviewSpend()
    current_agents: defaultdict[str, ReviewSpend] = defaultdict(ReviewSpend)
    previous_agents: defaultdict[str, ReviewSpend] = defaultdict(ReviewSpend)
    models: defaultdict[tuple[str, str], Spend] = defaultdict(Spend)
    flagged: list[tuple[bool, str, int, Entry]] = []

    for entry in entries:
        event = entry.event
        day = date.fromisoformat(event["occurred_at"][:10])
        if day < previous_start or day > end:
            continue
        if day < start:
            previous.add(event)
            previous_agents[event["agent"]].add(event)
            continue

        current.add(event)
        current_agents[event["agent"]].add(event)
        models[event["provider"], event["model"]].add(event)
        verdict = event.get("fibcatch_verdict")
        if verdict in FLAGGED_VERDICTS:
            rank = (verdict == "FAIL", event["occurred_at"], entry.sequence, entry)
            if len(flagged) < 10:
                heappush(flagged, rank)
            else:
                heappushpop(flagged, rank)

    comparable = current.calls > current.unpriced and previous.calls > previous.unpriced
    agents = []
    for name in current_agents.keys() | previous_agents.keys():
        after, before = current_agents[name], previous_agents[name]
        agents.append({
            "agent": name,
            "current": after.totals(),
            "previous": before.totals(),
            "change_nanos": _known_change(after, before) if comparable else None,
        })
    agents.sort(key=lambda row: (
        row["change_nanos"] is None, -abs(row["change_nanos"] or 0), row["agent"]
    ))
    ranked_models = [
        {"provider": provider, "model": model, "calls": spend.calls, "known_nanos": spend.nanos}
        for (provider, model), spend in sorted(models.items(), key=lambda pair: (-pair[1].nanos, pair[0]))
        if spend.amount is not None
    ]
    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "previous_start": previous_start.isoformat(),
        "previous_end": previous_end.isoformat(),
        "current": current.totals(),
        "previous": previous.totals(),
        "change_nanos": _known_change(current, previous) if comparable else None,
        "agents": agents,
        "models": ranked_models,
        "flagged": [_flagged_receipt(entry) for _, _, _, entry in sorted(flagged, reverse=True)],
    }
