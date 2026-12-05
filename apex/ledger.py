import hashlib
import hmac
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .events import Event, utc_timestamp

GENESIS = "0" * 64
SCHEMA_VERSION = 1
HASH = re.compile(r"[0-9a-f]{64}")
LEDGER_ID = re.compile(r"[0-9a-f]{32}")
SCHEMA = (
    """CREATE TABLE calls (
        sequence INTEGER PRIMARY KEY CHECK (sequence > 0),
        call_id TEXT NOT NULL UNIQUE,
        recorded_at TEXT NOT NULL,
        event_json TEXT NOT NULL,
        previous_hash TEXT NOT NULL,
        hash TEXT NOT NULL
    )""",
    """CREATE TRIGGER calls_no_update BEFORE UPDATE ON calls
        BEGIN SELECT RAISE(ABORT, 'calls are append-only'); END""",
    """CREATE TRIGGER calls_no_delete BEFORE DELETE ON calls
        BEGIN SELECT RAISE(ABORT, 'calls are append-only'); END""",
    """CREATE TABLE ledger_head (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        ledger_id TEXT NOT NULL,
        sequence INTEGER NOT NULL CHECK (sequence >= 0),
        hash TEXT NOT NULL,
        signature TEXT NOT NULL
    )""",
    """CREATE TABLE budget (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        limit_nanos INTEGER CHECK (limit_nanos >= 0)
    )""",
)


class ChainBroken(RuntimeError):
    pass


class CallConflict(ValueError):
    pass


@dataclass(frozen=True)
class Checkpoint:
    ledger_id: str
    sequence: int
    hash: str
    signature: str


@dataclass(frozen=True)
class Entry:
    sequence: int
    event: Event
    recorded_at: str
    previous_hash: str
    hash: str


@dataclass(frozen=True)
class Snapshot:
    head: Checkpoint
    entries: list[Entry]
    budget_nanos: int | None


def canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


class Ledger:
    def __init__(self, path: Path, signing_key: bytes):
        self.path = path.resolve()
        self.signing_key = signing_key

    def _connect(self, *, create: bool = False) -> sqlite3.Connection:
        mode = "rwc" if create else "rw"
        db = sqlite3.connect(
            f"{self.path.as_uri()}?mode={mode}", uri=True, isolation_level=None, timeout=5
        )
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA recursive_triggers = ON")
        db.execute("PRAGMA synchronous = FULL")
        return db

    def _sign(self, domain: str, *parts: object) -> str:
        message = canonical_json([domain, *parts]).encode("ascii")
        return hmac.new(self.signing_key, message, hashlib.sha256).hexdigest()

    def _head_signature(self, ledger_id: str, sequence: int, entry_hash: str) -> str:
        return self._sign("apex-checkpoint-v1", ledger_id, sequence, entry_hash)

    def _valid_checkpoint(self, head: Checkpoint) -> bool:
        return (
            isinstance(head.ledger_id, str)
            and LEDGER_ID.fullmatch(head.ledger_id) is not None
            and type(head.sequence) is int
            and head.sequence >= 0
            and isinstance(head.hash, str)
            and HASH.fullmatch(head.hash) is not None
            and isinstance(head.signature, str)
            and HASH.fullmatch(head.signature) is not None
            and hmac.compare_digest(
                head.signature, self._head_signature(head.ledger_id, head.sequence, head.hash)
            )
        )

    def initialize(self) -> Checkpoint:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(self._connect(create=True)) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version:
                head = self._read_head(db)
                self._check_tail(db, head)
                return head
            if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise ChainBroken("The database already contains tables without a ledger version.")
            for statement in SCHEMA:
                db.execute(statement)
            ledger_id = uuid4().hex
            signature = self._head_signature(ledger_id, 0, GENESIS)
            db.execute(
                "INSERT INTO ledger_head VALUES (1, ?, 0, ?, ?)", (ledger_id, GENESIS, signature)
            )
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            return Checkpoint(ledger_id, 0, GENESIS, signature)

    def _read_head(self, db: sqlite3.Connection) -> Checkpoint:
        if db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            raise ChainBroken("The ledger schema version is missing or unsupported.")
        row = db.execute(
            "SELECT ledger_id, sequence, hash, signature FROM ledger_head WHERE id = 1"
        ).fetchone()
        if row is None:
            raise ChainBroken("The signed ledger head is missing.")
        head = Checkpoint(**dict(row))
        if not self._valid_checkpoint(head):
            raise ChainBroken("The ledger head signature could not be verified.")
        return head

    def _read_entry(
        self, row: sqlite3.Row, ledger_id: str, sequence: int, previous_hash: str
    ) -> Entry:
        if row["sequence"] != sequence or row["previous_hash"] != previous_hash:
            raise ChainBroken(f"The link to entry #{sequence} is missing or has changed.")
        if not all(
            isinstance(row[field], str) for field in ("event_json", "recorded_at", "hash", "previous_hash")
        ) or not HASH.fullmatch(row["hash"]):
            raise ChainBroken(f"Entry #{sequence} has invalid stored fields.")
        expected_hash = self._sign(
            "apex-call-v1", ledger_id, sequence, previous_hash, row["recorded_at"], row["event_json"]
        )
        if not hmac.compare_digest(row["hash"], expected_hash):
            raise ChainBroken(f"Entry #{sequence} has changed.")
        event = json.loads(row["event_json"])
        if event["call_id"] != row["call_id"]:
            raise ChainBroken(f"The call ID for entry #{sequence} has changed.")
        return Entry(sequence, event, row["recorded_at"], previous_hash, row["hash"])

    def _check_tail(self, db: sqlite3.Connection, head: Checkpoint) -> None:
        tail = db.execute("SELECT * FROM calls ORDER BY sequence DESC LIMIT 1").fetchone()
        if tail is None:
            if head.sequence != 0 or head.hash != GENESIS:
                raise ChainBroken("The signed ledger head points to a missing entry.")
        else:
            entry = self._read_entry(tail, head.ledger_id, head.sequence, tail["previous_hash"])
            if entry.hash != head.hash:
                raise ChainBroken("The last entry differs from the signed ledger head.")

    def append(self, event: Event) -> tuple[Entry, str, bool]:
        body = canonical_json(event)
        with closing(self._connect()) as db, db:
            # Serialize retries and new calls with the head update in one transaction.
            db.execute("BEGIN IMMEDIATE")
            head = self._read_head(db)
            self._check_tail(db, head)
            existing = db.execute(
                "SELECT * FROM calls WHERE call_id = ?", (event["call_id"],)
            ).fetchone()
            if existing is not None:
                entry = self._read_entry(
                    existing, head.ledger_id, existing["sequence"], existing["previous_hash"]
                )
                if existing["event_json"] != body:
                    raise CallConflict("This call_id already has different metadata.")
                return entry, head.ledger_id, True

            sequence = head.sequence + 1
            recorded_at = utc_timestamp(datetime.now(UTC))
            entry_hash = self._sign("apex-call-v1", head.ledger_id, sequence, head.hash, recorded_at, body)
            db.execute(
                "INSERT INTO calls VALUES (?, ?, ?, ?, ?, ?)",
                (sequence, event["call_id"], recorded_at, body, head.hash, entry_hash),
            )
            db.execute(
                "UPDATE ledger_head SET sequence = ?, hash = ?, signature = ? WHERE id = 1",
                (sequence, entry_hash, self._head_signature(head.ledger_id, sequence, entry_hash)),
            )
            return Entry(sequence, event, recorded_at, head.hash, entry_hash), head.ledger_id, False

    def snapshot(self, checkpoint: Checkpoint | None = None, *, through: int | None = None) -> Snapshot:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN")
            head = self._read_head(db)
            entries = []
            previous_hash = GENESIS
            for sequence, row in enumerate(db.execute("SELECT * FROM calls ORDER BY sequence"), 1):
                entry = self._read_entry(row, head.ledger_id, sequence, previous_hash)
                entries.append(entry)
                previous_hash = entry.hash
            if head.sequence != len(entries) or head.hash != previous_hash:
                raise ChainBroken("The entries do not reach the signed ledger head.")

            if checkpoint is not None:
                self._check_saved_checkpoint(checkpoint, head, entries)
            if through is not None and through != head.sequence:
                if not 0 <= through < head.sequence:
                    raise IndexError("The requested sequence is outside this ledger.")
                # Verify the whole ledger above before issuing a historical checkpoint.
                entries = entries[:through]
                last_hash = entries[-1].hash if entries else GENESIS
                head = Checkpoint(
                    head.ledger_id, through, last_hash,
                    self._head_signature(head.ledger_id, through, last_hash),
                )
            budget = db.execute("SELECT limit_nanos FROM budget WHERE id = 1").fetchone()
            return Snapshot(head, entries, budget["limit_nanos"] if budget else None)

    def _check_saved_checkpoint(
        self, checkpoint: Checkpoint, head: Checkpoint, entries: list[Entry]
    ) -> None:
        if not self._valid_checkpoint(checkpoint) or checkpoint.ledger_id != head.ledger_id:
            raise ChainBroken("The saved checkpoint does not belong to this ledger.")
        if checkpoint.sequence > head.sequence:
            raise ChainBroken("The ledger ends before the saved checkpoint.")
        checkpoint_hash = entries[checkpoint.sequence - 1].hash if checkpoint.sequence else GENESIS
        if checkpoint.hash != checkpoint_hash:
            raise ChainBroken("The ledger differs from the saved checkpoint.")

    def set_budget(self, limit_nanos: int | None) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO budget VALUES (1, ?)
                   ON CONFLICT (id) DO UPDATE SET limit_nanos = excluded.limit_nanos""",
                (limit_nanos,),
            )
