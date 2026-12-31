# Copyright 2026 masa@kugel
"""
Transaction counts of the item, category and promotion reports (#388).

They count transactions the way the sales report does:

- sales count = sales (101) - voided sales (201)
- return count = returns (102) - voided returns (202)
- net count = sales count - return count; it can be negative, e.g. on the day
  an item sold earlier is returned

The unit is a transaction, not a line: a transaction counts once in a row
however many of its lines fall in that row. A transaction is its stored
document (``_id``), as in the payment report (#230): transaction_no restarts at
every open and repeats across terminals.

A total counts each transaction once, so it is not the sum of the rows: a sale
with items in two categories is one transaction in the report total.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Hashable

from app.enums.transaction_type import TransactionType

SALE = TransactionType.NormalSales.value
RETURN = TransactionType.ReturnSales.value
VOID_SALE = TransactionType.VoidSales.value
VOID_RETURN = TransactionType.VoidReturn.value

# A row's transactions, each once with its type: the $group accumulator of a row
ROW_TRANSACTIONS = {"$addToSet": {"id": "$_id", "type": "$transaction_type"}}


def _number_of(transactions: str, transaction_type: int) -> dict:
    return {
        "$size": {
            "$filter": {
                "input": transactions,
                "as": "t",
                "cond": {"$eq": ["$$t.type", transaction_type]},
            }
        }
    }


def count_fields(transactions: str = "$row_transactions") -> dict[str, dict]:
    """
    Projection of a row's three counts from its ROW_TRANSACTIONS set.

    Args:
        transactions: The field holding the row's set of {id, type}

    Returns:
        sales_transaction_count, return_transaction_count and transaction_count (net)
    """
    sales = {"$subtract": [_number_of(transactions, SALE), _number_of(transactions, VOID_SALE)]}
    returns = {"$subtract": [_number_of(transactions, RETURN), _number_of(transactions, VOID_RETURN)]}
    return {
        "sales_transaction_count": sales,
        "return_transaction_count": returns,
        "transaction_count": {"$subtract": [sales, returns]},
    }


COUNT_FIELD_NAMES = ("sales_transaction_count", "return_transaction_count", "transaction_count")


def tally_stages() -> list[dict]:
    """
    Stages that count each transaction once, by transaction type.

    They follow stages that leave one document per counted line, still carrying
    the transaction's ``_id`` and ``transaction_type``.

    Returns:
        Stages giving {_id: {type}, n}
    """
    return [
        {"$group": {"_id": {"id": "$_id", "type": "$transaction_type"}}},
        {"$group": {"_id": {"type": "$_id.type"}, "n": {"$sum": 1}}},
    ]


def tally_by_group_stages(group: str) -> list[dict]:
    """
    Stages that count each transaction once per group, and once in all groups together.

    They follow stages that leave one document per counted line, still carrying
    the transaction's ``_id`` and ``transaction_type``. Each transaction is
    gathered once with its groups; its first group also counts it for the
    whole report, so one pass gives both.

    Args:
        group: Expression of a line's group, e.g. its category code; a missing
            value is the group ""

    Returns:
        Stages giving {_id: {group, type}, n, first}: n counts the group's
        transactions, and the sum of first over the groups counts each once
    """
    return [
        {
            "$group": {
                "_id": {"id": "$_id", "type": "$transaction_type"},
                "groups": {"$addToSet": {"$ifNull": [group, ""]}},
            }
        },
        {"$unwind": {"path": "$groups", "includeArrayIndex": "position"}},
        {
            "$group": {
                "_id": {"group": "$groups", "type": "$_id.type"},
                "n": {"$sum": 1},
                "first": {"$sum": {"$cond": [{"$eq": ["$position", 0]}, 1, 0]}},
            }
        },
    ]


@dataclass(frozen=True)
class TransactionCounts:
    """A row's or a total's counts."""

    sales: int = 0
    returns: int = 0

    @property
    def net(self) -> int:
        return self.sales - self.returns

    @classmethod
    def of(cls, by_type: Counter) -> "TransactionCounts":
        """From the number of distinct transactions of each type."""
        return cls(
            sales=by_type[SALE] - by_type[VOID_SALE],
            returns=by_type[RETURN] - by_type[VOID_RETURN],
        )


def counts_by(
    rows: list[dict], key: Callable[[dict], Hashable] = lambda _id: None, number: str = "n"
) -> dict[Any, TransactionCounts]:
    """
    The counts in the output of tally_stages or tally_by_group_stages, per group.

    Args:
        rows: Output of the stages
        key: The group of a row, from its ``_id``; by default all rows are one group (None)
        number: The field holding the number of transactions

    Returns:
        group -> its counts; a group without transactions is absent
    """
    tallies: dict[Any, Counter] = defaultdict(Counter)
    for row in rows or []:
        tallies[key(row["_id"])][row["_id"].get("type")] += row.get(number, 0)
    return {group: TransactionCounts.of(by_type) for group, by_type in tallies.items()}


def report_counts(rows: list[dict], number: str = "n") -> TransactionCounts:
    """The counts of a whole report: from tally_stages, or from tally_by_group_stages with number="first"."""
    return counts_by(rows, number=number).get(None, TransactionCounts())


def whole_result(results: list[dict], limit: int, page: int, unbounded: bool) -> bool:
    """
    True when a paged result holds every row, so its totals need no narrowing to its rows.
    """
    return unbounded or (page <= 1 and len(results) < limit)
