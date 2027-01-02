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

Every field of the transaction is compared unless it is named below with the
reason a genuine repeat may differ in it, so a field added later is compared
until someone decides otherwise.
"""

from typing import Any

from kugel_common.models.documents.abstract_document import AbstractDocument
from kugel_common.models.documents.base_tranlog import BaseTransaction
from pydantic import BaseModel

# What the server decides at each attempt. A genuine repeat can differ in any of
# these, and has to be answered with the recorded transaction all the same.
_NOT_COMPARED = frozenset(AbstractDocument.model_fields) | {
    # The key the recorded transaction was looked up by.
    "tenant_id",
    "store_code",
    "cart_id",
    # Numbers and time: numbered anew on the server-numbered path. On the carried
    # path a difference is answered and reported instead (issue #190).
    "transaction_no",
    "receipt_no",
    "receipt_counter",
    "generate_date_time",
    # The terminal as it is now: its session, and who is signed in. A cart can also
    # be finished on another terminal of the store.
    "terminal_no",
    "open_counter",
    "business_counter",
    "staff",
    # Looked up at each return, and empty when that lookup fails.
    "store_name",
    # Receipt header, footer and invoice number, read from the settings each time.
    "additional_info",
    # Printed from all of the above.
    "receipt_text",
    "journal_text",
    "receipts",
    # Kept in the transaction status collection, never set by a finalize.
    "is_voided",
    "is_refunded",
}
_SALES_NOT_COMPARED = frozenset(
    {
        # A time, like generate_date_time.
        "reference_date_time",
        # Worked out from the payments and taxes, which are compared, and the
        # configured stamp duty table, which is the server's.
        "is_stamp_duty_applied",
        "stamp_duty_target_amount",
        "stamp_duty_amount",
    }
)

# A cart's line items have fields the transaction log lacks; these are compared as
# the log's own classes.
_LOG_MODELS = (BaseTransaction.LineItem, BaseTransaction.SalesInfo)


def _contents(source: BaseModel, skip: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Field name -> value, nested documents included; an unset field counts as its default."""
    model = next((known for known in _LOG_MODELS if isinstance(source, known)), type(source))
    contents = {}
    for name, field in model.model_fields.items():
        if name in skip:
            continue
        value = getattr(source, name, None)
        if value is None:
            value = field.get_default(call_default_factory=True)
        contents[name] = _plain(value)
    return contents


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _contents(value)
    if isinstance(value, list):
        return [_plain(entry) for entry in value]
    return value


def _differing(incoming: dict[str, Any], recorded: dict[str, Any]) -> list[str]:
    return [name for name in incoming if incoming[name] != recorded[name]]


def _describe(incoming: Any, recorded: Any) -> str:
    """What differs, by field name. Never by value: a payment's detail may identify a card."""
    if not isinstance(incoming, list) or not isinstance(recorded, list):
        return "contents differ"
    counts = f"carried {len(incoming)} entries vs recorded {len(recorded)}"
    if len(incoming) != len(recorded):
        return f"{counts}, contents differ"
    fields = {name for ours, theirs in zip(incoming, recorded) for name in _differing(ours, theirs)}
    return f"{counts}, differing in {'/'.join(sorted(fields))}"


def finalize_differences(incoming: BaseTransaction, recorded: BaseTransaction) -> dict[str, str]:
    """
    The parts of a finalize whose contents differ from the recorded transaction.

    Args:
        incoming: The transaction being finalized
        recorded: The transaction already recorded under the same cart_id

    Returns:
        Section name -> a description fit for a log line and the audit trail:
        counts, field names and totals only. Empty when the contents are the same.
    """
    ours, theirs = (_contents(tran, _NOT_COMPARED | {"sales"}) for tran in (incoming, recorded))
    differences = {name: _describe(ours[name], theirs[name]) for name in _differing(ours, theirs)}

    ours, theirs = (
        _contents(tran.sales or BaseTransaction.SalesInfo(), _SALES_NOT_COMPARED) for tran in (incoming, recorded)
    )
    changed_totals = [f"{name} carried {ours[name]} vs recorded {theirs[name]}" for name in _differing(ours, theirs)]
    if changed_totals:
        differences["totals"] = "; ".join(changed_totals)
    return differences
