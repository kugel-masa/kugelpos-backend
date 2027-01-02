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
"""How the APIs answer with print documents (issue #207)."""

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kugel_common.receipt.receipt_document import receipts_from_text
from kugel_common.utils.misc import to_lower_camel


class ReceiptDocumentSchema(BaseModel):
    """One document to print, on a sheet of paper of its own."""

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_lower_camel, from_attributes=True)

    type: str = Field("customer", description="Who the document is for")
    content: str = Field(..., description="The document: a print document as JSON, or plain text; see format")
    format: Literal["json", "text"] = Field("json", description="What content holds")
    print_required: bool = Field(True, description="Whether to print it when it is issued")
    print_copies: int = Field(1, description="Number of copies to print")
    printer_type: Optional[str] = Field(None, description="Which printer to use; null leaves it to the client")


# The field the responses declare beside receipt_text; content of the first equals it
Receipts = Annotated[
    list[ReceiptDocumentSchema],
    Field(default_factory=list, description="Documents to print, the customer's first"),
]


class ReceiptsResponse(BaseModel):
    """
    Base of the responses that declare ``receipts: Receipts`` beside ``receipt_text``.

    The list is made from ``receipt_text`` when none is given, so what is stored
    without a list, and everything that is always one document, answers with one too.
    """

    @model_validator(mode="after")
    def _fill_receipts(self):
        if not self.receipts:
            self.receipts = [ReceiptDocumentSchema.model_validate(d) for d in receipts_from_text(self.receipt_text)]
        return self
