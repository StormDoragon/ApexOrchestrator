from dataclasses import dataclass
from datetime import date, timedelta

from .events import Event, NANOS_PER_DOLLAR
from .ledger import Entry


@dataclass
class Spend:
    calls: int = 0
    nanos: int = 0
    unpriced: int = 0
    estimated: int = 0
    failed: int = 0

    def add(self, event: Event) -> None:
        self.calls += 1
        self.failed += event["status"] == "failed"
        if event["cost_nanos"] is None:
            self.unpriced += 1
        else:
            self.nanos += event["cost_nanos"]
            self.estimated += event["cost_source"] == "estimated"

    @property
    def amount(self) -> int | None:
        return self.nanos if not self.calls or self.calls > self.unpriced else None

    @property
    def average(self) -> int | None:
        priced = self.calls - self.unpriced
        return (self.nanos + priced // 2) // priced if priced else None


@dataclass
class Report:
    daily: dict[date, Spend]
    models: dict[tuple[str, str], Spend]
    recent: list[Entry]
    total: Spend


@dataclass
class Forecast:
    actual: Spend
    baseline: Spend
    days: int
    daily_average: int | None
    projected: int | None


def summarize(entries: list[Entry], today: date, days: int) -> Report:
    daily = {today - timedelta(days=ago): Spend() for ago in range(days - 1, -1, -1)}
    models: dict[tuple[str, str], Spend] = {}
    recent = []
    total = Spend()
    for entry in reversed(entries):
        event = entry.event
        day = date.fromisoformat(event["occurred_at"][:10])
        if day not in daily:
            continue
        daily[day].add(event)
        key = event["provider"], event["model"]
        models.setdefault(key, Spend()).add(event)
        total.add(event)
        if len(recent) < 6:
            recent.append(entry)

    ranked_models = dict(sorted(models.items(), key=lambda item: (-item[1].nanos, item[0])))
    return Report(daily, ranked_models, recent, total)


def forecast(entries: list[Entry], today: date) -> Forecast:
    actual, baseline = Spend(), Spend()
    actual_start = today - timedelta(days=29)
    baseline_start = today - timedelta(days=7)
    first_day = today
    for entry in entries:
        event = entry.event
        day = date.fromisoformat(event["occurred_at"][:10])
        first_day = min(first_day, day)
        if actual_start <= day <= today:
            actual.add(event)
        if baseline_start <= day < today:
            baseline.add(event)
    days = (today - max(first_day, baseline_start)).days
    if not days or baseline.amount is None:
        return Forecast(actual, baseline, days, None, None)
    daily_average = (baseline.nanos + days // 2) // days
    projected = (baseline.nanos * 30 + days // 2) // days
    return Forecast(actual, baseline, days, daily_average, projected)


def usd(nanos: int | None, exact: bool = False) -> str:
    if nanos is None:
        return "—"
    if exact or 0 < nanos < 10_000_000:
        dollars, fraction = divmod(nanos, NANOS_PER_DOLLAR)
        decimals = f"{fraction:09d}".rstrip("0").ljust(2, "0")
        return f"${dollars:,}.{decimals}"
    cents = (nanos + 5_000_000) // 10_000_000
    return f"${cents // 100:,}.{cents % 100:02d}"


def chart_ceiling(nanos: int) -> int:
    if not nanos:
        return NANOS_PER_DOLLAR
    nanos = max(4, nanos)
    magnitude = 10 ** (len(str(nanos)) - 1)
    return next(magnitude * tick for tick in (1, 2, 5, 10) if magnitude * tick >= nanos)


def signed_usd(nanos: int | None) -> str:
    if nanos is None or nanos == 0:
        return usd(nanos)
    return ("+" if nanos > 0 else "−") + usd(abs(nanos))
