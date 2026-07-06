"""SQLite persistence for event records (the Gateway's own ledger).

Deliberately mirrors the Account Service repository's shape, but this
is a *separate* database owned by a separate process — the services
share nothing but their HTTP contract.
"""
import json
import sqlite3
import threading
from decimal import Decimal

from ..domain import EventRecord

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id        TEXT PRIMARY KEY,
    account_id      TEXT NOT NULL,
    type            TEXT NOT NULL CHECK (type IN ('CREDIT', 'DEBIT')),
    amount_cents    INTEGER NOT NULL CHECK (amount_cents > 0),
    currency        TEXT NOT NULL,
    event_timestamp TEXT NOT NULL,
    metadata        TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_account
    ON events (account_id, event_timestamp);
"""


def _row_to_event(row: sqlite3.Row) -> EventRecord:
    return EventRecord(
        event_id=row["event_id"],
        account_id=row["account_id"],
        type=row["type"],
        amount=Decimal(row["amount_cents"]) / 100,
        currency=row["currency"],
        event_timestamp=row["event_timestamp"],
        metadata=json.loads(row["metadata"]) if row["metadata"] else None,
    )


class EventRepository:
    def __init__(self, db_path: str = ":memory:"):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)

    def insert(self, event: EventRecord) -> bool:
        """Returns False if event_id already exists (idempotent replay)."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO events"
                " (event_id, account_id, type, amount_cents, currency,"
                "  event_timestamp, metadata)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    event.account_id,
                    event.type,
                    int(event.amount * 100),
                    event.currency,
                    event.event_timestamp,
                    json.dumps(event.metadata) if event.metadata else None,
                ),
            )
            return cur.rowcount == 1

    def get(self, event_id: str) -> EventRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM events WHERE event_id = ?", (event_id,)
            ).fetchone()
        return _row_to_event(row) if row else None

    def list_for_account(self, account_id: str) -> list[EventRecord]:
        """Chronological by event timestamp, regardless of arrival order."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events WHERE account_id = ?"
                " ORDER BY event_timestamp ASC",
                (account_id,),
            ).fetchall()
        return [_row_to_event(r) for r in rows]

    def ping(self) -> bool:
        try:
            with self._lock:
                self._conn.execute("SELECT 1")
            return True
        except sqlite3.Error:
            return False
