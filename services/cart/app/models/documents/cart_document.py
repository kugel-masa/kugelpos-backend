# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from typing import Optional

from kugel_common.models.documents.base_document_model import BaseDocumentModel
from kugel_common.models.documents.base_tranlog import BaseTransaction
from app.models.documents.item_master_document import ItemMasterDocument
from app.models.documents.tax_master_document import TaxMasterDocument
from app.models.documents.settings_master_document import SettingsMasterDocument
from app.models.documents.promotion_master_document import PromotionMasterDocument


class CartDocument(BaseTransaction):
    """
    Document model representing a shopping cart.

    This class extends BaseTransaction and defines the structure for storing cart data
    including line items, totals, and reference to master data documents.
    """

    class CartLineItem(BaseTransaction.LineItem):
        """
        Represents an item in the shopping cart.

        Extends the base LineItem class with additional cart-specific attributes.
        """

        item_details: Optional[list[str]] = []  # Additional details about the item
        image_urls: Optional[list[str]] = []  # URLs to item images
        is_discount_restricted: Optional[bool] = False  # Flag indicating if discounts can be applied

    class ReferenceMasters(BaseDocumentModel):
        """
        Container for references to master data documents.

        Stores copies of relevant master data documents to avoid additional database lookups.
        """

        items: Optional[list[ItemMasterDocument]] = []  # Item master data
        taxes: Optional[list[TaxMasterDocument]] = []  # Tax configuration
        settings: Optional[list[SettingsMasterDocument]] = []  # System settings
        promotions: Optional[list[PromotionMasterDocument]] = []  # Promotion master data

    class PromotionFailure(BaseDocumentModel):
        """A promotion that could not be applied, so the cart may lack a discount (issue #408)."""

        promotion_type: Optional[str] = None  # What kind of promotion failed; None if the plugin does not say
        promotion_code: Optional[str] = None  # The promotion, when one alone is known to have failed

    cart_id: Optional[str] = None  # Unique identifier for the cart
    status: Optional[str] = None  # Current status of the cart (e.g., active, completed, abandoned)
    subtotal_amount: Optional[float] = 0.0  # Sum of line amounts, after line discounts, before subtotal discounts and tax
    balance_amount: Optional[float] = 0.0  # Final amount after all calculations
    line_items: Optional[list[CartLineItem]] = []  # Items in the cart
    masters: Optional[ReferenceMasters] = ReferenceMasters()  # References to master data
    # Of the last calculation of the totals; each calculation starts it over.
    # Kept on the cart so that the payment steps, which do not recalculate,
    # still answer with it.
    promotion_failures: list[PromotionFailure] = []
    # Client-carried cart phase 2 (issue #156). Carried in the snapshot so that
    # transaction numbering and time are deterministic across retries/backends.
    seq: Optional[int] = 0  # Per-open-session transaction sequence; 0 until first finalize
    # Monotonic revision of this cart (issue #165), incremented once per issued
    # snapshot. The signature covers it, so a replayed older envelope carries a
    # lower number than one the terminal has already been handed - which is what
    # makes a rollback visible after the fact. Detection only: a stateless
    # backend cannot know the high-water mark without a per-request write.
    revision: Optional[int] = 0
    # What the client undertook at creation (issue #192). Covered by the
    # signature, so a snapshot states which way this cart was opened and the
    # server needs no cache read to check it:
    #   True  - carried; nothing was written to the cache, so a snapshot-less
    #           request finds no cart and is refused by that alone
    #   False - not carried; presenting it as a snapshot is refused here, since
    #           the cache copy it would leave behind is what a later
    #           snapshot-less request would silently continue from
    #   None  - a cart created before this field existed; neither is refused
    carry_snapshot: Optional[bool] = None
    # Running receipt counter (issue #166): the terminal's count of finalized
    # transactions, seeded at open and advanced with seq. The printed receipt_no
    # is derived from it and the configured range, so the wrap lives in the
    # derivation and the counter itself stays monotonic.
    receipt_counter: Optional[int] = None
    # Client-stamped transaction time (set at bill), source of tranlog.generate_date_time
    transaction_datetime: Optional[str] = None
    # Where a cache-path cart lives, fixed when it is created and never changed:
    #   "redis"   - the Dapr cart store (normal)
    #   "mongodb" - the cache_cart collection, chosen while Redis was failing
    #   None      - a cart created before this field existed; treated as "redis"
    # A cart is never in both, so there is no stale copy to read when Redis
    # comes back. Unused on the carried path.
    cache_store: Optional[str] = None
