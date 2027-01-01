# Copyright 2026 masa@kugel
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""
The query parameters of a list endpoint: how many, which page, in what order (issue #305).

``limit`` had no bound: 0 meant "no limit" in AbstractRepository, so one request
could read a whole collection. ``page=0`` gave a negative skip and ``sort=a`` an
unhandled ValueError, both answered with 500. Each list endpoint now declares

    limit: int = Query(100, ge=1, le=MAX_LIST_LIMIT)
    page: int = Query(1, ge=1)
    sort: list[tuple[str, int]] = Depends(parse_sort)

where ``parse_sort = make_sort_parser(<its sortable fields>, default=<its order>)``.
"""
from typing import Callable, Iterable, Optional

from fastapi import Query
from fastapi.exceptions import RequestValidationError

# The most records one page of a list holds; the rest is on the next pages.
MAX_LIST_LIMIT = 1000

MAX_SORT_LENGTH = 500

_ORDERS = {"1": 1, "-1": -1}

_TIE_BREAKER = ("_id", 1)


def make_sort_parser(
    sortable_fields: Iterable[str],
    default: list[tuple[str, int]],
    unique_field: Optional[str] = None,
    default_is_indexed: bool = False,
) -> Callable[..., list[tuple[str, int]]]:
    """
    Build the FastAPI dependency that reads ``?sort=field1:1,field2:-1``.

    Only the named fields can be sorted by. That keeps a caller from making
    MongoDB sort on whatever it likes, and from learning the order of a field the
    endpoint does not return, such as a staff member's PIN.

    ``_id`` is added as the last key. MongoDB leaves the order of records that
    compare equal undefined, and may choose another one for the next page, so a
    record could be on two pages or on none. Now that a list can be read in full
    only page by page, the order has to be total. A sort by ``unique_field``
    leaves no tie, so it is passed on as it is and an index on the field still
    gives the order.

    Args:
        sortable_fields: Names of the fields the endpoint can be sorted by
        default: The order used when the request names none
        unique_field: A field no two records of the list share, if there is one
        default_is_indexed: An index gives the default order. It gives ties in
            one order too, and ``_id`` would make MongoDB sort every match itself.

    Returns:
        A dependency giving the (field, 1 or -1) pairs, ``_id`` last
        when they can leave a tie. Anything else in the parameter is refused with 422.
    """
    allowed = tuple(sortable_fields)

    def total_order(pairs: list[tuple[str, int]]) -> list[tuple[str, int]]:
        if any(field == unique_field for field, _ in pairs):
            return list(pairs)
        return [*pairs, _TIE_BREAKER]

    def refuse(reason: str, sort: str) -> RequestValidationError:
        return RequestValidationError(
            [{"type": "value_error", "loc": ("query", "sort"), "msg": reason, "input": sort}]
        )

    def parse_sort(
        sort: Optional[str] = Query(
            default=None,
            max_length=MAX_SORT_LENGTH,
            description=(
                "?sort=field1:1,field2:-1 (1 asc/-1 desc). Sortable fields: " + ", ".join(allowed)
            ),
        ),
    ) -> list[tuple[str, int]]:
        if sort is None:
            return list(default) if default_is_indexed else total_order(default)
        pairs = []
        for item in sort.split(","):
            field, separator, order = item.partition(":")
            if not separator or order not in _ORDERS:
                raise refuse("Each item must be <field>:1 or <field>:-1", sort)
            if field not in allowed:
                raise refuse("Unknown sort field. Sortable fields: " + ", ".join(allowed), sort)
            pairs.append((field, _ORDERS[order]))
        return total_order(pairs)

    return parse_sort


def sort_in_memory(records: list, sort: Optional[list[tuple[str, int]]]) -> list:
    """
    Sort records held in memory as MongoDB would: a missing value comes first.

    Comparing None with a value raises TypeError in Python, which answered a
    valid sort with 500.

    Args:
        records: Objects with the sorted fields as attributes
        sort: The (field, 1 or -1) pairs, or None to keep the order

    Returns:
        A new, sorted list
    """
    ordered = list(records)
    for field, order in reversed(sort or []):

        def key(record, field=field):
            value = getattr(record, field, None)
            return (value is not None, value if value is not None else 0)

        ordered.sort(key=key, reverse=order == -1)
    return ordered
