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
"""The slip of each payment made on a payment terminal, as lines of a receipt (issue #207)."""

import unicodedata
from datetime import datetime
from typing import Any, Optional

import wcwidth
from kugel_common.enums import TransactionType
from kugel_common.models.documents.base_tranlog import BaseTransaction
from kugel_common.receipt.abstract_receipt_data import AbstractReceiptData
from kugel_common.receipt.receipt_data_model import Line

from app.utils.payment_terminal_result import load_result, mask_card_number, mask_card_numbers_in

CUSTOMER_COPY = "お客様控え"
STORE_COPY = "店舗控え"

# A void or a cancelled cart gives no slip
_TITLES = {
    TransactionType.NormalSales.value: "キャッシュレス売上票",
    TransactionType.ReturnSales.value: "キャッシュレス返品票",
}
_TRANSACTION_TYPES = {"Sale": "売上", "Refund": "返品", "Void": "取消"}
_PAYMENT_METHODS = {
    "single": "一括",
    "installment": "分割",
    "bonus": "ボーナス",
    "bonusCombination": "ボーナス併用",
    "revolving": "リボ",
}
# The brands whose slip has a credit card's details
_CREDIT_BRANDS = ("Credit", "UnionPay")
_IN_INSTALLMENTS = ("分割", "ボーナス併用")


def cashless_slips(layout: AbstractReceiptData, tran: BaseTransaction, copy_name: str) -> list[Line]:
    """
    The slips of a transaction, one for each payment that has a terminal's result.

    Args:
        layout: The receipt the slips are printed on; builds the lines in its width
        tran: The transaction
        copy_name: Whose copy this is, printed under the title

    Returns:
        The lines, empty when there is nothing to print
    """
    title = _TITLES.get(tran.transaction_type)
    if title is None or (tran.sales is not None and tran.sales.is_cancelled):
        return []
    lines = []
    for payment in tran.payments or []:
        result = load_result(payment.external_payment_detail)
        if result:
            lines.append(layout.line_boarder())
            lines.append(layout.line_center(f"【 {title} 】"))
            lines.append(layout.line_center(f"({copy_name})"))
            slip = _credit_slip if _text(result.get("brand")) in _CREDIT_BRANDS else _common_slip
            lines.extend(slip(layout, result))
    return lines


def _common_slip(layout: AbstractReceiptData, result: dict[str, Any]) -> list[Line]:
    """What every kind of payment has: the slip of anything but a credit card, electronic money among it."""
    # ----+----+----+----+----+----+--
    # 12345678901234567890123456789012
    # ブランド                 Example
    # 金額                        \500
    # ご利用日時   2026/01/01 12:34:56
    # 取引番号                  TX-123
    # 番号            ************1234
    card_number = _text(result.get("maskedCardNumber"))
    number = _text(result.get("transactionNumber")) or _text(result.get("eMoneyTransactionNumber"))
    items = [
        ("ブランド", _text(result.get("brand"))),
        ("金額", _yen(layout, _amount(result))),
        ("ご利用日時", _date_time(result.get("transactionDateTime"))),
        ("取引番号", number),
        ("番号", mask_card_number(card_number, shown=4) if card_number else None),
    ]
    return _items(layout, items)


def _credit_slip(layout: AbstractReceiptData, result: dict[str, Any]) -> list[Line]:
    # ----+----+----+----+----+----+--
    # 12345678901234567890123456789012
    # 端末番号                   T-001
    # ご利用日時   2026/01/01 12:34:56
    # 取引内容                    売上
    # ブランド                  Credit
    # カード番号      ************1234
    # 支払区分                    分割
    # 分割回数                       3
    # 伝票番号                     123
    # 承認番号                  A12345
    # 金額                      \1,000
    method = _PAYMENT_METHODS.get(_text(result.get("paymentMethod")), _text(result.get("paymentMethod")))
    extras = result.get("vendorExtras")
    card_number = _text(result.get("maskedCardNumber"))
    items = [
        ("加盟店名", _text(result.get("storeName"))),
        ("電話番号", _text(extras.get("phoneNo")) if isinstance(extras, dict) else None),
        ("端末番号", _text(result.get("physicalTerminalId"))),
        ("ご利用日時", _date_time(result.get("transactionDateTime"))),
        ("取引内容", _TRANSACTION_TYPES.get(_text(result.get("transactionType")))),
        ("ブランド", _text(result.get("brand"))),
        ("ブランド詳細", _text(result.get("subBrand"))),
        ("カード番号", mask_card_number(card_number) if card_number else None),
        ("支払区分", method),
        ("分割回数", _installments(result.get("paymentDetail")) if method in _IN_INSTALLMENTS else None),
        ("伝票番号", _text(result.get("slipNumber"))),
        ("元伝票番号", _text(result.get("originalSlipNumber"))),
        ("承認番号", _text(result.get("approvalCode"))),
        ("処理通番", _text(result.get("sequenceNo"))),
        ("取引番号", _text(result.get("transactionNumber"))),
        ("銀聯番号", _text(result.get("unionPayNumber"))),
        ("銀聯送信日時", _text(result.get("unionPaySendDateTime"))),
        ("金額", _yen(layout, _amount(result))),
    ]
    lines = _items(layout, items)
    guidance = result.get("receiptGuidanceText")
    if isinstance(guidance, str):
        for row in guidance.splitlines():
            lines.extend(layout.line_left(part) for part in _rows(layout, mask_card_numbers_in(_text(row) or "")))
    return lines


def _amount(result: dict[str, Any]) -> Any:
    return result.get("amountTotal") if result.get("amountTotal") is not None else result.get("amount")


def _items(layout: AbstractReceiptData, items: list[tuple[str, Optional[str]]]) -> list[Line]:
    """The items that have a value."""
    return [line for label, value in items if value for line in _item(layout, label, value)]


def _item(layout: AbstractReceiptData, label: str, value: str) -> list[Line]:
    """Label and value on one line, or the value on lines of its own when they do not fit."""
    if wcwidth.wcswidth(label) + 1 + wcwidth.wcswidth(value) <= _width(layout):
        return [layout.line_split(label, value)]
    return [layout.line_left(label), *(layout.line_right(part) for part in _rows(layout, value))]


def _width(layout: AbstractReceiptData) -> int:
    # The strategy's configuration gives it as a string
    return int(layout.width)


def _rows(layout: AbstractReceiptData, text: str) -> list[str]:
    rows = [""]
    for character in text:
        if rows[-1] and wcwidth.wcswidth(rows[-1] + character) > _width(layout):
            rows.append("")
        rows[-1] += character
    return [row for row in rows if row]


def _text(value: Any) -> Optional[str]:
    """A value the terminal gave, as printable text; None when there is nothing to print."""
    if value is None or isinstance(value, (bool, dict, list)):
        return None
    # A control character would reach the printer as a command
    text = "".join(" " if unicodedata.category(character)[0] == "C" else character for character in str(value)).strip()
    return text or None


def _date_time(value: Any) -> Optional[str]:
    """ISO 8601 date and time as the receipt prints them; anything else as it came."""
    text = _text(value)
    # A date alone is left as it is, rather than printed with a time of midnight
    if text is None or len(text) <= len("2026-01-01"):
        return text
    try:
        return datetime.fromisoformat(text).strftime("%Y/%m/%d %H:%M:%S")
    except ValueError:
        return text


def _installments(value: Any) -> Optional[str]:
    """The number of installments: the first of the comma-separated payment details."""
    text = _text(value)
    return _text(text.split(",", 1)[0]) if text else None


def _yen(layout: AbstractReceiptData, value: Any) -> Optional[str]:
    try:
        return layout.yen(int(value)) if _text(value) else None
    except (ValueError, OverflowError):
        return _text(value)
