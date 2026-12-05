import re
from datetime import UTC, datetime
from typing import NotRequired, TypedDict

NANOS_PER_DOLLAR = 1_000_000_000
AMOUNT = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,9})?")
CALL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
PROVIDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


class InvalidEvent(ValueError):
    pass


class Event(TypedDict):
    call_id: str
    occurred_at: str
    provider: str
    model: str
    agent: str
    status: str
    input_tokens: int | None
    output_tokens: int | None
    cost_nanos: int | None
    cost_source: str
    fibcatch_verdict: NotRequired[str]


EVENT_FIELDS = (Event.__annotations__.keys() - {"cost_nanos"}) | {"cost_usd"}


def utc_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_usd(value: object) -> int:
    if not isinstance(value, str) or not AMOUNT.fullmatch(value):
        raise ValueError("Use a nonnegative USD decimal string with up to nine decimal places.")
    dollars, _, fraction = value.partition(".")
    return int(dollars) * NANOS_PER_DOLLAR + int(fraction.ljust(9, "0"))


def _label(payload: dict, name: str, max_length: int) -> str:
    value = payload.get(name)
    if isinstance(value, str):
        label = value.strip()
        if 0 < len(label) <= max_length and label.isprintable():
            return label
    raise InvalidEvent(f"{name} must be printable text of up to {max_length} characters.")


def _tokens(payload: dict, name: str) -> int | None:
    value = payload.get(name)
    if value is None or type(value) is int and 0 <= value <= 2**53 - 1:
        return value
    raise InvalidEvent(f"{name} must be a nonnegative safe integer or null.")


def parse_event(payload: object) -> Event:
    if not isinstance(payload, dict):
        raise InvalidEvent("Send one call as a JSON object.")
    if payload.keys() - EVENT_FIELDS:
        raise InvalidEvent("The request contains fields outside the call metadata schema.")

    call_id = payload.get("call_id")
    if not isinstance(call_id, str) or not CALL_ID.fullmatch(call_id):
        raise InvalidEvent("call_id must be a stable identifier of up to 128 characters.")
    occurred_at = payload.get("occurred_at")
    if not isinstance(occurred_at, str) or not TIMESTAMP.fullmatch(occurred_at):
        raise InvalidEvent("occurred_at must be an RFC 3339 timestamp with a UTC offset.")
    try:
        occurred_at = utc_timestamp(datetime.fromisoformat(occurred_at))
    except (ValueError, OverflowError) as exc:
        raise InvalidEvent("occurred_at is outside the supported date range.") from exc
    provider = payload.get("provider")
    if not isinstance(provider, str) or not PROVIDER.fullmatch(provider):
        raise InvalidEvent("provider must be a provider identifier such as openai or openrouter.")
    status = payload.get("status")
    if status not in ("succeeded", "failed"):
        raise InvalidEvent("status must be succeeded or failed.")

    cost = payload.get("cost_usd")
    try:
        cost_nanos = None if cost is None else parse_usd(cost)
    except ValueError as exc:
        raise InvalidEvent(f"cost_usd is invalid. {exc}") from exc
    if cost_nanos is None:
        cost_source = payload.get("cost_source", "unknown")
        if cost_source != "unknown":
            raise InvalidEvent("Use unknown cost_source when cost_usd is null.")
    else:
        cost_source = payload.get("cost_source", "reported")
        if cost_source not in ("reported", "estimated"):
            raise InvalidEvent("Use reported or estimated cost_source with a cost_usd.")

    event = Event(
        call_id=call_id,
        occurred_at=occurred_at,
        provider=provider.lower(),
        model=_label(payload, "model", 160),
        agent=_label(payload, "agent", 100),
        status=status,
        input_tokens=_tokens(payload, "input_tokens"),
        output_tokens=_tokens(payload, "output_tokens"),
        cost_nanos=cost_nanos,
        cost_source=cost_source,
    )
    verdict = payload.get("fibcatch_verdict")
    if verdict is not None:
        if verdict not in ("PASS", "WARN", "FAIL"):
            raise InvalidEvent("fibcatch_verdict must be PASS, WARN, FAIL, or null.")
        event["fibcatch_verdict"] = verdict
    return event
