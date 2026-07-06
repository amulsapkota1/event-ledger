"""SQLite persistence for transactions.

This is the only layer that contains SQL. Money is stored as integer
cents (never floats) so balance arithmetic is exact.
"""
import sqlite3
import threading
from decimal import Decimal

from ..domain import Transaction

_SCHEMA = """
CREATE TABLE IF NOT EXISTS transactions (
    event_id        TEXT PRIMARY KEY,
    account_id      TEXT NOT NULL,
    type            TEXT NOT NULL CHECK (type IN ('CREDIT', 'DEBIT')),
    amount_cents    INTEGER NOT NULL CHECK (amount_cents > 0),
    currency        TEXT NOT NULL,
    event_timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transactions_account
    ON transactions (account_id, event_timestamp);
"""


def _to_cents(amount: Decimal) -> int:
    return int(amount * 100)


def _to_decimal(cents: int) -> Decimal:
    return Decimal(cents) / 100


def _row_to_transaction(row: sqlite3.Row) -> Transaction:
    return Transaction(
        event_id=row["event_id"],
        account_id=row["account_id"],
        type=row["type"],
        amount=_to_decimal(row["amount_cents"]),
        currency=row["currency"],
        event_timestamp=row["event_timestamp"],
    )


class TransactionRepository:
    """All reads/writes go through a single shared connection.

    SQLite serializes writes internally; the lock additionally guards
    the connection object against concurrent use from FastAPI's
    threadpool workers.
    """

    def __init__(self, db_path: str = ":memory:"):
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.executescript(_SCHEMA)

    def insert(self, txn: Transaction) -> bool:
        """Insert a transaction. Returns False if event_id already exists
        (the PRIMARY KEY makes replays a no-op — idempotency is enforced
        by the database, not by a race-prone check-then-insert)."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO transactions"
                " (event_id, account_id, type, amount_cents, currency, event_timestamp)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    txn.event_id,
                    txn.account_id,
                    txn.type,
                    _to_cents(txn.amount),
                    txn.currency,
                    txn.event_timestamp,
                ),
            )
            return cur.rowcount == 1

    def get(self, event_id: str) -> Transaction | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM transactions WHERE event_id = ?", (event_id,)
            ).fetchone()
        return _row_to_transaction(row) if row else None

    def balance(self, account_id: str) -> Decimal:
        """Net balance = credits - debits, computed on read so the
        arrival order of events can never corrupt it."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN type = 'CREDIT'"
                " THEN amount_cents ELSE -amount_cents END), 0) AS cents"
                " FROM transactions WHERE account_id = ?",
                (account_id,),
            ).fetchone()
        return _to_decimal(row["cents"])

    def recent(self, account_id: str, limit: int = 10) -> list[Transaction]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM transactions WHERE account_id = ?"
                " ORDER BY event_timestamp DESC LIMIT ?",
                (account_id, limit),
            ).fetchall()
        return [_row_to_transaction(r) for r in rows]

    def count(self, account_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM transactions WHERE account_id = ?",
                (account_id,),
            ).fetchone()
        return row["n"]

    def ping(self) -> bool:
        try:
            with self._lock:
                self._conn.execute("SELECT 1")
            return True
        except sqlite3.Error:
            return False
