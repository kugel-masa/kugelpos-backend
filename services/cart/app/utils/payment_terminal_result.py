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
The result a payment terminal gave for a payment (issue #207).

The client hands it over as ``externalPaymentDetail`` when it adds a payment, and
when it returns or voids a transaction. It is an open object: the fields this
service reads are named below.

The result is stored as it came, ``rawResponse`` included. Masking card numbers is
the sender's part, before it sends the result. This service masks nothing it
stores, but it prints no more of a card number than the masked form, and logs
nothing of a result.
"""

import json
import re
from typing import Any, Iterable, Optional

from app.exceptions import (
    ExternalPaymentDetailInvalidException,
    ExternalPaymentTxnConflictException,
)

# Results are carried in the signed snapshot, so one may not grow without bound
MAX_RESULT_BYTES = 64_000

APPROVED = "Approved"
SALE_TYPES = ("Sale",)
# A refund made on the day of the sale can be the terminal's void of that sale
REVERSAL_TYPES = ("Refund", "Void")

# Twelve digits or more, in groups or not. A phone number has eleven at most, and a
# colon or a slash, which dates and times are written with, ends the number.
_LONG_NUMBER = re.compile(r"\d(?:[ \t\u3000.,_·・\-‐‑‒–—−ー－]{0,2}\d){11,}")
_MASK_CHARACTERS = re.compile(r"[*＊xXＸ#●•・]")


def mask_card_number(text: str, shown: int = 10) -> str:
    """The number with every digit but the last four hidden; one that is masked already is left alone.

    Args:
        text: A card number, whole or masked, with or without separators
        shown: How many digits a masked number may show; the first six and last four by default

    Returns:
        ``text`` if it shows four digits or fewer, or if it is masked and shows no
        more than ``shown``; otherwise ``text`` masked
    """
    digits = sum(character.isdigit() for character in text)
    if digits <= 4 or (digits <= shown and _MASK_CHARACTERS.search(text)):
        return text
    hidden = digits - 4
    masked = []
    for character in text:
        if character.isdigit() and hidden > 0:
            hidden -= 1
            character = "*"
        masked.append(character)
    return "".join(masked)


def mask_card_numbers_in(text: str) -> str:
    """Free text with every number that is as long as a card number masked."""
    return _LONG_NUMBER.sub(lambda found: mask_card_number(found.group()), text)


def check_result(payment: dict[str, Any], transaction_types: tuple[str, ...]) -> None:
    """Refuse a payment whose terminal result does not say that this payment was made.

    A payment without a result passes: the client settled it some other way, as
    before there were results.

    Args:
        payment: The payment as requested
        transaction_types: What the terminal may have done for this request

    Raises:
        ExternalPaymentDetailInvalidException: The result is empty or too large, was not
            approved, is for another kind of transaction or from training mode, or names
            no amount or another one
    """
    result = payment.get("external_payment_detail")
    if result is None:
        return
    problem = _problem_of(result, payment.get("amount"), transaction_types)
    if problem:
        # Names and no values: the result can identify a card
        raise ExternalPaymentDetailInvalidException(
            f"Payment terminal result refused: payment_code->{payment.get('payment_code')}, {problem}"
        )


def _problem_of(result: dict[str, Any], amount: Any, transaction_types: tuple[str, ...]) -> Optional[str]:
    if not result:
        return "it is empty"
    try:
        size = len(dump_result(result).encode("utf-8"))
    except UnicodeEncodeError:
        return "it has text that is not valid Unicode"
    if size > MAX_RESULT_BYTES:
        return f"it has {size} bytes, over the limit of {MAX_RESULT_BYTES}"
    if result.get("status") != APPROVED:
        return f"status is not {APPROVED}"
    if result.get("transactionType") not in transaction_types:
        return f"transactionType is not {' or '.join(transaction_types)}"
    if result.get("trainingMode") not in (None, False):
        return "the terminal was in training mode"
    requested = _whole_yen(amount)
    if requested is None or requested <= 0:
        return "the amount is not a positive whole number"
    named = {name: result[name] for name in ("amountTotal", "amount") if result.get(name) is not None}
    if not named:
        return "it names neither amountTotal nor amount"
    differing = [name for name, value in named.items() if _whole_yen(value) != requested]
    if differing:
        return f"{' and '.join(differing)} differs from the payment's amount"
    return None


def _whole_yen(value: Any) -> Optional[int]:
    """The amount as an integer, never by way of a rounded float; None when it is not one."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,15}", value):
        return int(value)
    return None


def dump_result(result: dict[str, Any]) -> str:
    """The result as the JSON string a payment line stores."""
    return json.dumps(result, ensure_ascii=False)


def load_result(stored: Optional[str]) -> dict[str, Any]:
    """The result a payment line stores; empty when it has none."""
    return json.loads(stored) if stored else {}


def record_result(line: Any, payment: dict[str, Any]) -> None:
    """Put the terminal's result and transaction id of a requested payment on its payment line.

    Args:
        line: The payment line of the cart or the transaction
        payment: The payment as requested; its result has passed ``check_result``
    """
    result = payment.get("external_payment_detail")
    line.external_payment_detail = None if result is None else dump_result(result)
    line.payment_txn_id = payment.get("payment_txn_id") or None


def result_with_txn_id(line: Any) -> Optional[str]:
    """The terminal's result of a payment line as the API answers it: JSON, with the line's ``payment_txn_id``."""
    if line.external_payment_detail is None:
        return None
    return dump_result({**load_result(line.external_payment_detail), "payment_txn_id": line.payment_txn_id})


def payments_not_yet_recorded(lines: Iterable[Any], payments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Leave out the payments that are in the cart already, by their ``payment_txn_id``.

    A client that lost the answer sends the payment again. The customer was charged
    once, so it is recorded once.

    Args:
        lines: The cart's payment lines
        payments: The payments as requested

    Returns:
        The payments to record, in the order given; those without an id are always among them

    Raises:
        ExternalPaymentTxnConflictException: An id is in use for a different payment
    """
    known = {line.payment_txn_id: _contents_of_line(line) for line in lines if line.payment_txn_id}
    remaining = []
    for payment in payments:
        txn_id = payment.get("payment_txn_id")
        contents = _contents_of_request(payment)
        if not txn_id:
            remaining.append(payment)
        elif txn_id not in known:
            known[txn_id] = contents
            remaining.append(payment)
        elif not _same_payment(contents, known[txn_id]):
            raise ExternalPaymentTxnConflictException(
                f"payment_txn_id is in use for a different payment: payment_txn_id->{txn_id}, "
                f"payment_code->{payment.get('payment_code')}"
            )
    return remaining


def refuse_repeated_txn_ids(payments: list[dict[str, Any]]) -> None:
    """Refuse a return or a void that gives one terminal transaction for two of its payments.

    Raises:
        ExternalPaymentTxnConflictException: Two payments have the same ``payment_txn_id``
    """
    ids = [payment["payment_txn_id"] for payment in payments if payment.get("payment_txn_id")]
    if len(ids) != len(set(ids)):
        raise ExternalPaymentTxnConflictException("Two payments of the request have the same payment_txn_id")


def _contents_of_line(line: Any) -> dict[str, Any]:
    return {
        "payment_code": line.payment_code,
        "amount": line.deposit_amount,
        "detail": line.detail,
        "variant_code": line.variant_code,
        "external_payment_detail": load_result(line.external_payment_detail),
    }


def _contents_of_request(payment: dict[str, Any]) -> dict[str, Any]:
    return {
        "payment_code": payment.get("payment_code"),
        "amount": payment.get("amount"),
        "detail": payment.get("detail"),
        "variant_code": payment.get("variant_code"),
        "external_payment_detail": payment.get("external_payment_detail") or {},
    }


def _same_payment(requested: dict[str, Any], recorded: dict[str, Any]) -> bool:
    # A request may leave out a variant that the sale then chose
    return all(
        requested[name] == recorded[name] for name in requested if name != "variant_code" or requested[name] is not None
    )
