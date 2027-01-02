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
"""The list of print documents a transaction carries (issue #207)."""

import json

import pytest
from pydantic import BaseModel, ConfigDict

from kugel_common.models.documents.base_tranlog import BaseTransaction
from kugel_common.receipt.abstract_receipt_data import AbstractReceiptData, ReceiptData
from kugel_common.receipt.receipt_document import ReceiptDocument, receipts_from_text, receipts_of
from kugel_common.schemas.receipt_document import Receipts, ReceiptsResponse
from kugel_common.utils.misc import to_lower_camel

PRINT_DOCUMENT = json.dumps({"schemaVersion": "1.0", "elements": []})


class _Strategy(AbstractReceiptData):
    def make_receipt_header(self, model, page):
        page.lines.append(self.line_center("HEADER"))

    def make_receipt_body(self, model, page):
        pass

    def make_receipt_footer(self, model, page):
        pass


class _Response(ReceiptsResponse):
    model_config = ConfigDict(populate_by_name=True, alias_generator=to_lower_camel)
    receipt_text: str | None = None
    receipts: Receipts


class _Model(BaseModel):
    tenant_id: str = "t1"
    store_code: str = "s1"
    terminal_no: int = 1


def test_a_strategy_gives_the_customers_document_and_receipt_text_is_its_content():
    data = _Strategy("default", 32).make_receipt_data(_Model())

    (document,) = data.receipts
    assert document.model_dump() == {
        "type": "customer",
        "content": data.receipt_text,
        "format": "json",
        "print_required": True,
        "print_copies": 1,
        "printer_type": None,
    }


@pytest.mark.parametrize(
    "first",
    [
        pytest.param(ReceiptDocument(content="other"), id="other content"),
        pytest.param(ReceiptDocument(type="merchant", content=PRINT_DOCUMENT), id="not the customer's"),
    ],
)
def test_a_list_that_disagrees_with_receipt_text_is_refused(first):
    with pytest.raises(ValueError):
        ReceiptData(receipt_text=PRINT_DOCUMENT, journal_text="", receipts=[first])


def test_more_documents_may_follow_the_customers():
    documents = [
        ReceiptDocument(content=PRINT_DOCUMENT),
        ReceiptDocument(type="merchant", content="copy", format="text"),
    ]

    data = ReceiptData(receipt_text=PRINT_DOCUMENT, journal_text="", receipts=documents)

    assert data.receipts == documents


@pytest.mark.parametrize(
    "text,expected",
    [
        pytest.param(PRINT_DOCUMENT, "json", id="print document"),
        pytest.param("Total 100\nThanks", "text", id="plain text"),
        pytest.param("<Print><Page/></Print>", "text", id="xml from before #139"),
        pytest.param("12345", "text", id="text that happens to parse as JSON"),
    ],
)
def test_the_format_is_read_from_the_text(text, expected):
    (document,) = receipts_from_text(text)
    assert (document.content, document.format) == (text, expected)


@pytest.mark.parametrize("text", [None, ""])
def test_nothing_printed_gives_no_document(text):
    assert receipts_from_text(text) == []
    assert _Response(receipt_text=text).receipts == []


@pytest.mark.parametrize("stored", [{}, {"receipts": None}, {"receipts": []}])
def test_a_record_stored_without_a_list_reads_as_one_document(stored):
    record = BaseTransaction(**{"receipt_text": PRINT_DOCUMENT, **stored})

    assert receipts_of(record) == [ReceiptDocument(content=PRINT_DOCUMENT)]


def test_a_stored_list_is_read_as_it_is():
    documents = [
        ReceiptDocument(content=PRINT_DOCUMENT),
        ReceiptDocument(type="merchant", content="copy", format="text"),
    ]
    stored = BaseTransaction(receipt_text=PRINT_DOCUMENT, receipts=documents).model_dump()

    assert stored["receipts"][1]["print_copies"] == 1
    assert receipts_of(BaseTransaction(**stored)) == documents


def test_a_response_answers_in_camel_case_and_fills_the_list():
    (document,) = _Response(receipt_text="plain").model_dump(by_alias=True)["receipts"]
    assert document == {
        "type": "customer",
        "content": "plain",
        "format": "text",
        "printRequired": True,
        "printCopies": 1,
        "printerType": None,
    }


def test_a_response_keeps_the_list_it_is_given():
    documents = [ReceiptDocument(content="a", print_copies=2), ReceiptDocument(type="merchant", content="b")]

    answered = _Response(receipt_text="a", receipts=documents)

    assert [(d.type, d.print_copies) for d in answered.receipts] == [("customer", 2), ("merchant", 1)]
