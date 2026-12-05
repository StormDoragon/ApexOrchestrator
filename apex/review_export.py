import hmac
import json
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta

from .ledger import HASH, Checkpoint, Ledger, Snapshot, canonical_json
from .review import build_review


FORMAT = "apex-weekly-review-v1"
EARLIEST_END = date.min + timedelta(days=13)


def parse_review_end(value: str, *, today: date | None = None) -> date:
    try:
        end = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Use a review end date in YYYY-MM-DD format.") from exc
    if value != end.isoformat():
        raise ValueError("Use a review end date in YYYY-MM-DD format.")
    if end < EARLIEST_END:
        raise ValueError("The end date must allow two full weeks of history.")
    if end >= (today or datetime.now(UTC).date()):
        raise ValueError("Choose a completed UTC day for the review end date.")
    return end


def _signature(payload: dict, signing_key: bytes) -> str:
    message = canonical_json([FORMAT, payload]).encode("ascii")
    return hmac.digest(signing_key, message, "sha256").hex()


def make_bundle(snapshot: Snapshot, end: date, signing_key: bytes) -> dict:
    """Export the report at exactly the head of an already verified snapshot."""
    parse_review_end(end.isoformat())
    if snapshot.head.sequence != len(snapshot.entries):
        raise ValueError("The review entries must end at the supplied checkpoint.")
    payload = {
        "format": FORMAT,
        "checkpoint": asdict(snapshot.head),
        "report": build_review(snapshot.entries, end),
    }
    return {**payload, "signature": _signature(payload, signing_key)}


def _unique_fields(pairs: list) -> dict:
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("The review file contains a duplicate JSON field.")
        result[name] = value
    return result


def read_bundle(contents: str) -> object:
    return json.loads(contents, object_pairs_hook=_unique_fields)


def verify_bundle(ledger: Ledger, bundle: object) -> Checkpoint:
    if not isinstance(bundle, dict) or bundle.keys() != {"format", "checkpoint", "report", "signature"}:
        raise ValueError("Invalid weekly review file.")
    if bundle["format"] != FORMAT:
        raise ValueError("Unsupported weekly review format.")
    signature = bundle["signature"]
    payload = {key: bundle[key] for key in ("format", "checkpoint", "report")}
    if (
        not isinstance(signature, str)
        or not HASH.fullmatch(signature)
        or not hmac.compare_digest(signature, _signature(payload, ledger.signing_key))
    ):
        raise ValueError("The review signature does not match the file and signing key.")

    report = payload["report"]
    if not isinstance(report, dict) or not isinstance(payload["checkpoint"], dict):
        raise ValueError("The review report or checkpoint is malformed.")
    end = parse_review_end(report.get("end"))
    try:
        checkpoint = Checkpoint(**payload["checkpoint"])
    except TypeError as exc:
        raise ValueError("The review checkpoint is malformed.") from exc
    snapshot = ledger.snapshot(checkpoint)
    rebuilt = build_review(snapshot.entries[:checkpoint.sequence], end)
    # Canonical JSON distinguishes true, 1.0 and 1, which Python equality conflates.
    if canonical_json(rebuilt) != canonical_json(report):
        raise ValueError("The review does not match the calls through its checkpoint.")
    return checkpoint
