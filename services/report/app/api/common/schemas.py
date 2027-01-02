# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from pydantic import BaseModel, ConfigDict, Field
from typing import Optional, TypeVar

from kugel_common.schemas.receipt_document import Receipts, ReceiptsResponse
from kugel_common.utils.misc import to_lower_camel


# Base Schema Model with camelCase JSON field conversion
class BaseSchemaModel(BaseModel):
    """
    Base schema model that all other schema models should inherit from.
    Converts snake_case Python fields to camelCase JSON fields for API consistency.
    """

    model_config = ConfigDict(populate_by_name=True, alias_generator=to_lower_camel)


# Generic type for use in generic models
T = TypeVar("T")


# Transaction response schema
class BaseTranResponse(BaseSchemaModel):
    """
    Base schema for transaction response data.

    Contains the core identifiers for a transaction that has been processed.
    """

    tenant_id: str  # Tenant identifier
    store_code: str  # Store identifier
    terminal_no: int  # Terminal number
    transaction_no: int  # Unique transaction number


# Report template schemas for different aspects of sales reports
class SalesReportTemplate(BaseSchemaModel):
    """
    Template for sales amount, quantity, and count reporting.

    Used for various sales metrics like gross sales, net sales, discounts, etc.
    """

    amount: float  # Total monetary amount
    quantity: int  # Total quantity of items
    count: int  # Count of transactions or line items


class TaxReportTemplate(BaseSchemaModel):
    """
    Template for tax reporting.

    Contains details about a specific tax category and amounts.
    """

    tax_name: str  # Name of the tax (e.g., "Sales Tax", "VAT")
    tax_amount: float  # Total tax amount collected
    target_amount: float  # Amount of sales to which tax was applied
    target_quantity: int  # Quantity of items to which tax was applied


class PaymentVariantReportTemplate(BaseSchemaModel):
    """
    One variant (sub-code) of a payment method in the breakdown (issue #311).

    ``variant_code`` is None for the payments taken without a variant.
    """

    variant_code: Optional[str] = None
    variant_name: Optional[str] = None
    amount: float
    count: int


class PaymentReportTemplate(BaseSchemaModel):
    """
    Template for payment method reporting.

    Aggregates payments by payment method, with a breakdown by variant.
    """

    payment_name: str  # Name of payment method (e.g., "Cash", "Credit Card")
    amount: float  # Total amount paid using this method
    count: int  # Number of transactions using this method
    payment_code: Optional[str] = None  # Code of the payment method (issue #311)
    variants: list[PaymentVariantReportTemplate] = Field(default_factory=list)  # Breakdown by variant (issue #311)


class CashInOutReportTemplate(BaseSchemaModel):
    """
    Template for cash in/out reporting.

    Tracks cash movements in the drawer not related to sales.
    """

    amount: float  # Total amount of cash added or removed
    count: int  # Number of cash in/out operations


class CashBalanceReportTemplate(BaseSchemaModel):
    """
    Template for cash balance reporting.

    Tracks the expected and actual cash in drawer, plus movements.
    """

    logical_amount: float  # Expected cash amount based on transactions
    non_cash_change: float = 0.0  # Change given by payments other than cash, taken off logical_amount
    physical_amount: Optional[float] = None  # Actual counted cash amount (if available)
    difference_amount: Optional[float] = None  # Difference between logical and physical amounts
    cash_in: CashInOutReportTemplate = None  # Cash added to drawer (float, paid-in)
    cash_out: CashInOutReportTemplate = None  # Cash removed from drawer (payouts, loans)


class MissingRangeTemplate(BaseSchemaModel):
    """Transaction numbers of one session that had not reached report when it was settled (#343)."""

    terminal_no: Optional[int] = None
    business_date: Optional[str] = None
    business_counter: Optional[int] = None
    first: int
    last: int


class BaseSalesReportResponse(BaseSchemaModel, ReceiptsResponse):
    """
    Base schema for comprehensive sales report responses.

    Contains all sales metrics, taxes, payments, and cash balances for a
    specific reporting period (terminal session or business day).
    """

    tenant_id: str  # Tenant identifier
    store_code: str  # Store identifier
    terminal_no: Optional[int] = None  # Terminal number (if report is for specific terminal)
    business_date: Optional[str] = None  # Business date in YYYYMMDD format (None for date range)
    business_date_from: Optional[str] = None  # Start date for date range reports
    business_date_to: Optional[str] = None  # End date for date range reports
    open_counter: Optional[int] = None  # Open counter (if report is for specific session)
    business_counter: Optional[int] = None  # Business counter
    sales_gross: SalesReportTemplate  # Gross sales before discounts
    sales_net: SalesReportTemplate  # Net sales after all discounts
    discount_for_lineitems: SalesReportTemplate  # Discounts applied to individual items
    discount_for_subtotal: SalesReportTemplate  # Discounts applied to subtotal
    returns: SalesReportTemplate  # Returned items
    taxes: list[TaxReportTemplate]  # List of tax details by category
    payments: list[PaymentReportTemplate]  # List of payments by method
    cash: CashBalanceReportTemplate  # Cash balance and movements
    receipt_text: Optional[str] = None  # Formatted receipt text (if available)
    journal_text: Optional[str] = None  # Formatted journal text (if available)
    receipts: Receipts
    # Daily reports only: what had not arrived when the sessions were settled (#343)
    missing_count: Optional[int] = None
    missing_ranges: Optional[list[MissingRangeTemplate]] = None


# Tenant management schemas
class BaseTenantCreateRequest(BaseSchemaModel):
    """
    Base schema for tenant creation request.

    Used to initialize a new tenant in the report service.
    """

    tenant_id: str  # Tenant identifier to create


class BaseTenantCreateResponse(BaseSchemaModel):
    """
    Base schema for tenant creation response.

    Confirms the tenant was successfully created.
    """

    tenant_id: str  # Created tenant identifier


class CategoryReportItem(BaseSchemaModel):
    """
    Schema for a single category in the category report.
    Contains aggregated sales metrics for a product category.
    """
    category_code: str
    category_name: str
    gross_amount: float
    discount_amount: float
    net_amount: float
    quantity: int
    discount_quantity: int
    transaction_count: int
    # Transaction counts (#388): transactionCount is the net count (sales - returns).
    # Null in a daily report saved before these counts, or a period that includes one.
    sales_transaction_count: Optional[int] = None
    return_transaction_count: Optional[int] = None


class BaseCategoryReportResponse(BaseSchemaModel, ReceiptsResponse):
    """
    Base schema for category-based sales report responses.
    Contains sales metrics aggregated by product category for a specific reporting period.
    """
    tenant_id: str
    store_code: str
    terminal_no: Optional[int] = None
    business_date: Optional[str] = None  # Business date (None for date range)
    business_date_from: Optional[str] = None  # Start date for date range reports
    business_date_to: Optional[str] = None  # End date for date range reports
    open_counter: Optional[int] = None
    business_counter: Optional[int] = None
    categories: list[CategoryReportItem]
    total_gross_amount: float
    total_discount_amount: float
    total_net_amount: float
    total_quantity: int
    total_discount_quantity: int
    total_transaction_count: int
    # Each transaction once (#388); null as the rows' counts are
    total_sales_transaction_count: Optional[int] = None
    total_return_transaction_count: Optional[int] = None
    receipt_text: Optional[str] = None
    journal_text: Optional[str] = None
    receipts: Receipts
    # Daily reports only: what had not arrived when the sessions were settled (#343)
    missing_count: Optional[int] = None
    missing_ranges: Optional[list[MissingRangeTemplate]] = None


class ItemReportItem(BaseSchemaModel):
    """Item sales data within a category"""
    item_code: Optional[str] = None
    item_name: Optional[str] = None
    gross_amount: Optional[float] = 0.0
    discount_amount: Optional[float] = 0.0
    net_amount: Optional[float] = 0.0
    quantity: Optional[int] = 0
    discount_quantity: Optional[int] = 0
    transaction_count: Optional[int] = 0
    # Transaction counts (#388): transactionCount is the net count (sales - returns).
    # Null in a daily report saved before these counts, or a period that includes one.
    sales_transaction_count: Optional[int] = None
    return_transaction_count: Optional[int] = None


class CategoryWithItems(BaseSchemaModel):
    """Category containing item sales data"""
    category_code: Optional[str] = None
    category_name: Optional[str] = None
    items: Optional[list[ItemReportItem]] = []
    category_total_gross_amount: Optional[float] = 0.0
    category_total_discount_amount: Optional[float] = 0.0
    category_total_net_amount: Optional[float] = 0.0
    category_total_quantity: Optional[int] = 0
    category_total_discount_quantity: Optional[int] = 0
    category_total_transaction_count: Optional[int] = 0
    category_total_sales_transaction_count: Optional[int] = None
    category_total_return_transaction_count: Optional[int] = None


class BaseItemReportResponse(BaseSchemaModel, ReceiptsResponse):
    """
    Base schema for item-based sales report responses grouped by categories.
    Contains detailed sales metrics for individual items organized by their product categories.
    """
    tenant_id: str
    store_code: str
    terminal_no: Optional[int] = None
    business_date: Optional[str] = None  # Business date (None for date range)
    business_date_from: Optional[str] = None  # Start date for date range reports
    business_date_to: Optional[str] = None  # End date for date range reports
    open_counter: Optional[int] = None
    business_counter: Optional[int] = None
    categories: list[CategoryWithItems]
    total_gross_amount: float
    total_discount_amount: float
    total_net_amount: float
    total_quantity: int
    total_discount_quantity: int
    total_transaction_count: int
    # Each transaction once (#388); null as the rows' counts are
    total_sales_transaction_count: Optional[int] = None
    total_return_transaction_count: Optional[int] = None
    receipt_text: Optional[str] = None
    journal_text: Optional[str] = None
    receipts: Receipts
    # Daily reports only: what had not arrived when the sessions were settled (#343)
    missing_count: Optional[int] = None
    missing_ranges: Optional[list[MissingRangeTemplate]] = None


class PaymentSummaryItem(BaseSchemaModel):
    """One payment method in the payment report, with its breakdown by variant (issue #311)."""
    payment_code: str
    payment_name: str
    count: int
    amount: float
    ratio: float  # Share of the total amount, in percent
    variants: list[PaymentVariantReportTemplate] = Field(default_factory=list)


class PaymentTotal(BaseSchemaModel):
    """Totals across every payment method in the payment report."""
    count: int
    amount: float


class BasePaymentReportResponse(BaseSchemaModel, ReceiptsResponse):
    """
    Base schema for payment report responses (issue #329).

    Answers camelCase like the other reports, and leaves out the stored
    document's internal fields (shard_key, etag, created_at, updated_at).
    """
    tenant_id: str
    store_code: str
    store_name: Optional[str] = None
    terminal_no: Optional[int] = None
    business_date: Optional[str] = None  # Business date (None for date range)
    business_date_from: Optional[str] = None  # Start date for date range reports
    business_date_to: Optional[str] = None  # End date for date range reports
    open_counter: Optional[int] = None
    business_counter: Optional[int] = None
    report_scope: str
    report_type: str = "payment"
    payment_summary: list[PaymentSummaryItem] = Field(default_factory=list)
    total: PaymentTotal
    receipt_text: Optional[str] = None
    journal_text: Optional[str] = None
    receipts: Receipts
    # Daily reports only: what had not arrived when the sessions were settled (#343)
    missing_count: Optional[int] = None
    missing_ranges: Optional[list[MissingRangeTemplate]] = None
    generate_date_time: Optional[str] = None
    staff: Optional[dict] = None


class PromotionReportItem(BaseSchemaModel):
    """One promotion in the promotion report."""
    promotion_code: Optional[str] = None
    promotion_type: Optional[str] = None
    gross_amount: Optional[float] = 0.0
    discount_amount: Optional[float] = 0.0
    net_amount: Optional[float] = 0.0
    quantity: Optional[int] = 0
    transaction_count: Optional[int] = 0
    # Transaction counts (#388): transactionCount is the net count (sales - returns).
    # Null in a daily report saved before these counts, or a period that includes one.
    sales_transaction_count: Optional[int] = None
    return_transaction_count: Optional[int] = None


class BasePromotionReportResponse(BaseSchemaModel, ReceiptsResponse):
    """
    Base schema for promotion report responses (issue #329).

    Answers camelCase like the other reports, and leaves out the stored
    document's internal fields (shard_key, etag, created_at, updated_at).
    """
    tenant_id: Optional[str] = None
    store_code: Optional[str] = None
    store_name: Optional[str] = None
    terminal_no: Optional[int] = None
    business_date: Optional[str] = None
    business_date_from: Optional[str] = None
    business_date_to: Optional[str] = None
    open_counter: Optional[int] = None
    business_counter: Optional[int] = None
    report_scope: Optional[str] = None
    report_type: Optional[str] = "promotion"
    # Optional like the document's field, so a document the maker accepted always answers
    promotions: Optional[list[PromotionReportItem]] = Field(default_factory=list)
    total_gross_amount: Optional[float] = 0.0
    total_discount_amount: Optional[float] = 0.0
    total_net_amount: Optional[float] = 0.0
    total_quantity: Optional[int] = 0
    total_transaction_count: Optional[int] = 0
    # Each transaction once (#388); null as the rows' counts are
    total_sales_transaction_count: Optional[int] = None
    total_return_transaction_count: Optional[int] = None
    receipt_text: Optional[str] = None
    journal_text: Optional[str] = None
    receipts: Receipts
    # Daily reports only: what had not arrived when the sessions were settled (#343)
    missing_count: Optional[int] = None
    missing_ranges: Optional[list[MissingRangeTemplate]] = None
    generate_date_time: Optional[str] = None
    staff: Optional[dict] = None
