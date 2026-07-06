"""Business logic for account state.

Depends only on the repository interface and domain models — no HTTP,
no SQL. This is where idempotency semantics are decided.
"""
from ..domain import AccountSummary, Transaction
from ..repository.transactions import TransactionRepository


class AccountService:
    def __init__(self, repository: TransactionRepository):
        self._repo = repository

    def apply_transaction(self, txn: Transaction) -> tuple[Transaction, bool]:
        """Apply a transaction exactly once.

        Returns (record, created). On a replayed event_id the stored
        record is returned unchanged — even if the replay carries a
        different payload, the first write wins.
        """
        if self._repo.insert(txn):
            return txn, True
        return self._repo.get(txn.event_id), False

    def get_balance(self, account_id: str):
        return self._repo.balance(account_id)

    def get_account(self, account_id: str) -> AccountSummary:
        return AccountSummary(
            account_id=account_id,
            balance=self._repo.balance(account_id),
            transaction_count=self._repo.count(account_id),
            recent_transactions=self._repo.recent(account_id),
        )

    def ping(self) -> bool:
        return self._repo.ping()
