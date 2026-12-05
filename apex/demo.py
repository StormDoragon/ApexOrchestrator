import random
from datetime import UTC, datetime, timedelta

from .events import Event, NANOS_PER_DOLLAR, utc_timestamp
from .ledger import Ledger

MODELS = (
    ("anthropic", "claude-sonnet-4-6", 3, 15),
    ("openai", "gpt-4.1", 2, 8),
    ("google", "gemini-2.5-pro", 1.25, 10),
    ("openai", "gpt-4.1-mini", 0.4, 1.6),
)
AGENTS = ("research-agent", "n8n-daily-digest", "content-review", "support-triage")


def seed_demo(ledger: Ledger) -> None:
    randomizer = random.Random(17)
    now = datetime.now(UTC)
    for ago in range(29, -1, -1):
        day = (now - timedelta(days=ago)).replace(hour=0, minute=0, second=0, microsecond=0)
        calls = (48, 91, 65, 83, 52, 61, 37)[ago] if ago < 7 else randomizer.randrange(16, 47)
        end = now if ago == 0 else day + timedelta(hours=23)
        if ago == 0:
            calls = round(calls * (end - day) / timedelta(days=1))
        for number in range(calls):
            fraction = (number + 1) / (calls + 1)
            at = day + (end - day) * fraction
            provider, model, input_rate, output_rate = randomizer.choices(
                MODELS, weights=(36, 31, 20, 13)
            )[0]
            input_tokens = randomizer.randrange(6000, 120000)
            output_tokens = randomizer.randrange(400, 4500)
            failed = randomizer.random() < 0.018
            cost = (
                None if failed else round(1000 * (input_tokens * input_rate + output_tokens * output_rate))
            )
            event = Event(
                call_id=f"sample-{day:%Y%m%d}-{number + 1:03}",
                occurred_at=utc_timestamp(at),
                provider=provider,
                model=model,
                agent=randomizer.choice(AGENTS),
                status="failed" if failed else "succeeded",
                input_tokens=None if failed else input_tokens,
                output_tokens=None if failed else output_tokens,
                cost_nanos=cost,
                cost_source="unknown" if failed else "estimated",
            )
            if event["agent"] == "content-review" and not failed:
                event["fibcatch_verdict"] = ("WARN", "PASS", "PASS", "FAIL", "PASS")[number % 5]
            ledger.append(event)
    ledger.set_budget(240 * NANOS_PER_DOLLAR)
