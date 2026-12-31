# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from typing import Optional, List
from kugel_common.models.documents.abstract_document import AbstractDocument
from kugel_common.models.documents.base_document_model import BaseDocumentModel


class ItemReportDocument(AbstractDocument):
    """
    Document model representing an item-based sales report grouped by categories.
    
    This class defines the structure for storing aggregated sales data for individual items,
    organized by their product categories. It provides detailed insights into sales performance
    at the item level while maintaining category grouping for better organization.
    """
    
    class ItemReportItem(BaseDocumentModel):
        """
        Represents sales data for a specific item.
        
        Contains aggregated metrics for a single product item including
        sales amounts, discounts, and quantities.
        """
        item_code: Optional[str] = None
        item_name: Optional[str] = None
        gross_amount: Optional[float] = 0.0  # 総売上
        discount_amount: Optional[float] = 0.0  # 値引
        net_amount: Optional[float] = 0.0  # 純売上
        quantity: Optional[int] = 0  # 点数
        discount_quantity: Optional[int] = 0  # 値引点数
        transaction_count: Optional[int] = 0  # Net transaction count
        # Transaction counts (#388): transaction_count is the net count (sales - returns).
        # The sales and return counts are None in a daily report saved before them.
        sales_transaction_count: Optional[int] = None  # Sales (101) - voided sales (201)
        return_transaction_count: Optional[int] = None  # Returns (102) - voided returns (202)
    
    class CategoryWithItems(BaseDocumentModel):
        """
        Represents a category containing multiple items.
        
        Groups items by category and includes category-level totals.
        """
        category_code: Optional[str] = None
        category_name: Optional[str] = None
        items: Optional[List["ItemReportDocument.ItemReportItem"]] = []
        category_total_gross_amount: Optional[float] = 0.0
        category_total_discount_amount: Optional[float] = 0.0
        category_total_net_amount: Optional[float] = 0.0
        category_total_quantity: Optional[int] = 0
        category_total_discount_quantity: Optional[int] = 0
        category_total_transaction_count: Optional[int] = 0  # Each transaction once, net
        category_total_sales_transaction_count: Optional[int] = None
        category_total_return_transaction_count: Optional[int] = None
    
    # Report metadata
    tenant_id: Optional[str] = None
    store_code: Optional[str] = None
    store_name: Optional[str] = None
    terminal_no: Optional[int] = None
    business_date: Optional[str] = None  # Single date (None for date range)
    business_date_from: Optional[str] = None  # Start date for date range reports
    business_date_to: Optional[str] = None  # End date for date range reports
    open_counter: Optional[int] = None
    business_counter: Optional[int] = None
    report_scope: Optional[str] = None  # "flash" or "daily"
    report_type: Optional[str] = "item"
    
    # Category data with items
    categories: Optional[List[CategoryWithItems]] = []
    
    # Summary totals
    total_gross_amount: Optional[float] = 0.0
    total_discount_amount: Optional[float] = 0.0
    total_net_amount: Optional[float] = 0.0
    total_quantity: Optional[int] = 0
    total_discount_quantity: Optional[int] = 0
    total_transaction_count: Optional[int] = 0  # Each transaction once, net (#388)
    total_sales_transaction_count: Optional[int] = None
    total_return_transaction_count: Optional[int] = None
    
    # Output formats
    receipt_text: Optional[str] = None
    journal_text: Optional[str] = None
    # Daily reports only: what had not arrived when the sessions were settled (#343)
    missing_count: Optional[int] = None
    missing_ranges: Optional[list[dict]] = None  # [{terminal_no, business_date, business_counter, first, last}]
    generate_date_time: Optional[str] = None
    staff: Optional[dict] = None