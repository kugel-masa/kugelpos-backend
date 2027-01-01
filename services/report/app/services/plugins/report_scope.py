# Copyright 2026 masa@kugel
"""
Narrowing a report maker's query to one settled session (#343).

A settlement freezes the daily reports of exactly one session. The makers
select by business date and open counter, which is not enough: the open counter
starts again at 1 when a terminal is registered again, so two sessions can share
a date and an open counter. A settlement therefore passes:

- ``extra_match``: conditions added to the query, e.g. the session's
  business_counter and the settlement's cutoff on ``created_at``;
- ``unbounded``: drop the paging stages, so the frozen report holds everything.

A report asked for one session by its ``business_counter`` is narrowed the same
way (#354), and ``NOTHING_IN_SCOPE`` gives the empty report.
"""

from typing import Any, Optional

_NO_DOCUMENT = {"_id": {"$in": []}}

# generate_report arguments for a report over no log at all
NOTHING_IN_SCOPE = {
    "extra_match": _NO_DOCUMENT,
    "cash_extra_match": _NO_DOCUMENT,
    "open_close_extra_match": _NO_DOCUMENT,
}


def scope_pipeline(pipeline: list[dict], extra_match: Optional[dict], unbounded: bool) -> list[dict]:
    """
    Apply a settlement's scope to an aggregation pipeline.

    Args:
        pipeline: The maker's pipeline; its first stage is the ``$match``
        extra_match: Conditions to add to that ``$match``, or None
        unbounded: True to remove the top-level ``$skip`` / ``$limit`` stages

    Returns:
        The pipeline to run (a new list; the input is not changed)
    """
    scoped = list(pipeline)
    if extra_match:
        if not scoped or "$match" not in scoped[0]:
            raise ValueError("a report pipeline must start with $match")
        scoped[0] = {"$match": {**scoped[0]["$match"], **extra_match}}
    if unbounded:
        scoped = [stage for stage in scoped if "$skip" not in stage and "$limit" not in stage]
    return scoped


def scope_filter(filter: dict, extra_match: Optional[dict]) -> dict:
    """Add a settlement's conditions to a find() filter."""
    return {**filter, **extra_match} if extra_match else filter


def _with_session(match: Optional[dict], business_counter: Optional[int]) -> Optional[dict]:
    """Add the session a report was asked for to the conditions, if one was named."""
    if business_counter is None:
        return match
    return {"business_counter": business_counter, **(match or {})}


def scope_of(kwargs: dict[str, Any], business_counter: Optional[int]) -> tuple[Optional[dict], bool]:
    """
    Read the scope a caller passed through generate_report's keyword arguments.

    Args:
        kwargs: generate_report's further keyword arguments
        business_counter: The session the report is for, or None for every session

    Returns:
        (conditions to add to the transactions' ``$match`` or None, unbounded)
    """
    return _with_session(kwargs.get("extra_match"), business_counter), bool(kwargs.get("unbounded", False))


def cash_scope_of(kwargs: dict[str, Any], business_counter: Optional[int]) -> Optional[dict]:
    """The conditions for cash logs; a settlement names them apart from the transactions."""
    return _with_session(kwargs.get("cash_extra_match", kwargs.get("extra_match")), business_counter)


def open_close_scope_of(kwargs: dict[str, Any], business_counter: Optional[int]) -> Optional[dict]:
    """
    The conditions for open/close logs.

    ``extra_match`` does not apply to them: a settlement's names transaction ids.
    """
    return _with_session(kwargs.get("open_close_extra_match"), business_counter)
