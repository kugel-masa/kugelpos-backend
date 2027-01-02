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
"""The print documents of one transaction, slip or report (issue #207)."""

import json
from typing import Any, Literal, Optional

from kugel_common.models.documents.base_document_model import BaseDocumentModel

CUSTOMER = "customer"
MERCHANT = "merchant"  # The copy the store keeps


class ReceiptDocument(BaseDocumentModel):
    """
    One document to print, on a sheet of paper of its own.

    A list of these holds the customer's document first, and its content is the
    ``receipt_text`` beside the list.
    """

    type: str = CUSTOMER  # Who the document is for
    content: str  # A print document serialized as JSON, or plain text; see format
    format: Literal["json", "text"] = "json"
    print_required: bool = True  # False: kept and shown, but not printed when issued
    print_copies: int = 1  # Sheets to print of this document
    printer_type: Optional[str] = None  # Which printer; None leaves it to the reader


def receipts_from_text(receipt_text: Optional[str]) -> list[ReceiptDocument]:
    """The list for a record that has only ``receipt_text``: one document, or none when it is empty."""
    if not receipt_text:
        return []
    return [ReceiptDocument(content=receipt_text, format=_format_of(receipt_text))]


def receipts_of(record: Any) -> list[ReceiptDocument]:
    """The documents of a stored record, whether or not it was stored with a list."""
    return getattr(record, "receipts", None) or receipts_from_text(record.receipt_text)


def _format_of(text: str) -> str:
    # Some reports print plain text, and records from before #139 hold XML
    try:
        return "json" if isinstance(json.loads(text), dict) else "text"
    except ValueError:
        return "text"
