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
Whether two finalizes of one cart carry the same contents (issue #193).

The recorded transaction holds its own contents, so they are compared directly
rather than through a digest stored beside them: transactions recorded before
this check existed are covered too.

Numbers and time are not contents. A repeat carrying other numbers is answered
with the recorded transaction and reported (issue #190).
"""

from typing import Any

from kugel_common.models.documents.base_tranlog import BaseTransaction

_DISCOUNT_FIELDS = ("discount_type", "discount_value", "discount_amount")
_LINE_FIELDS = ("line_no", "item_code", "quantity", "unit_price", "amount", "is_cancelled")
_PAYMENT_FIELDS = ("payment_code", "variant_code", "amount", "deposit_amount", "detail")
_TOTAL_FIELDS = (
    "total_amount",
    "total_amount_with_tax",
    "tax_amount",
    "total_quantity",
    "total_discount_amount",
    "change_amount",
)


def _values(source: Any, fields: tuple[str, ...]) -> tuple:
    return tuple(getattr(source, field, None) for field in fields)


def _rows(source: Any, name: str, fields: tuple[str, ...]) -> list[tuple]:
    return [_values(row, fields) for row in getattr(source, name, None) or []]


def _line_rows(tran: BaseTransaction) -> list[tuple]:
    return [
        (*_values(line, _LINE_FIELDS), _rows(line, "discounts", _DISCOUNT_FIELDS))
        for line in getattr(tran, "line_items", None) or []
    ]


def finalize_differences(incoming: BaseTransaction, recorded: BaseTransaction) -> dict[str, str]:
    """
    The parts of a finalize whose contents differ from the recorded transaction.

    Args:
        incoming: The transaction being finalized
        recorded: The transaction already recorded under the same cart_id

    Returns:
        Section name -> a description fit for a log line and the audit trail:
        counts and totals only, since a payment's detail may identify a card.
        Empty when the contents are the same.
    """
    differences: dict[str, str] = {}
    sections = {
        "line_items": (_line_rows(incoming), _line_rows(recorded)),
        "subtotal_discounts": tuple(_rows(t, "subtotal_discounts", _DISCOUNT_FIELDS) for t in (incoming, recorded)),
        "payments": tuple(_rows(t, "payments", _PAYMENT_FIELDS) for t in (incoming, recorded)),
    }
    for name, (carried, holds) in sections.items():
        if carried != holds:
            differences[name] = f"carried {len(carried)} entries vs recorded {len(holds)}, contents differ"

    changed_totals = []
    for field in _TOTAL_FIELDS:
        carried, holds = (getattr(getattr(t, "sales", None), field, None) or 0 for t in (incoming, recorded))
        if carried != holds:
            changed_totals.append(f"{field} carried {carried} vs recorded {holds}")
    if changed_totals:
        differences["totals"] = "; ".join(changed_totals)
    return differences
