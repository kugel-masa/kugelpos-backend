# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from typing import Any, Dict, List
from abc import ABC, abstractmethod
from types import SimpleNamespace
import logging

from kugel_common.utils.misc import get_app_time_str
from kugel_common.utils.log_utils import mask_loggable

from app.models.repositories.tranlog_repository import TranlogRepository
from app.models.repositories.cash_in_out_log_repository import CashInOutLogRepository
from app.models.repositories.open_close_log_repository import OpenCloseLogRepository
from app.models.documents.sales_report_document import SalesReportDocument
from app.models.documents.cash_in_out_log import CashInOutLog
from app.models.documents.open_close_log import OpenCloseLog
from app.enums.transaction_type import TransactionType
from app.services.report_plugin_interface import IReportPlugin
from app.services.plugins.sales_report_receipt_data import SalesReportReceiptData
from app.services.expected_cash import CASH_PAYMENT_CODE, cash_difference, cash_sales_of, expected_cash, summarize_cash_logs
from app.utils.payment_variant_breakdown import add_payment_with_variant, sort_variant_breakdown
from app.services.plugins.report_scope import (
    cash_scope_of,
    open_close_scope_of,
    scope_filter,
    scope_of,
    scope_pipeline,
)
from app.services.report_merge import merge_sales, merged_document

logger = logging.getLogger(__name__)


class SalesReportMaker(IReportPlugin):
    """
    Plugin class that generates sales reports.
    Aggregates data from transaction logs, cash in/out logs, and open/close logs to create sales reports.
    Implements the IReportPlugin interface.
    """

    def __init__(
        self,
        tran_repository: TranlogRepository,
        cash_in_out_log_repository: CashInOutLogRepository,
        open_close_log_repository: OpenCloseLogRepository,
    ):
        """
        Constructor

        Args:
            tran_repository: Transaction log repository
            cash_in_out_log_repository: Cash in/out log repository
            open_close_log_repository: Open/close log repository
        """
        self.tran_repository = tran_repository
        self.cash_in_out_log_repository = cash_in_out_log_repository
        self.open_close_log_repository = open_close_log_repository

    def merge(self, reports: list[dict], **header) -> SalesReportDocument:
        """Several sessions' frozen daily reports as one (#343)."""
        return merged_document(SalesReportDocument, merge_sales(reports), header, SalesReportReceiptData("Sales Report", 32))

    def from_saved(self, report: dict) -> SalesReportDocument:
        """A frozen daily report as it was stored (#343)."""
        return SalesReportDocument(**report)

    async def generate_report(
        self,
        store_code: str,
        terminal_no: int,
        business_counter: int,
        business_date: str,
        open_counter: int,
        report_scope: str,
        report_type: str,
        limit: int,
        page: int,
        sort: list[tuple[str, int]],
        business_date_from: str = None,
        business_date_to: str = None,
        **kwargs,
    ) -> dict[str, Any]:
        """
        Generate a sales report

        Args:
            store_code: Store code
            business_date: Business date (used when date range not specified)
            open_counter: Open counter
            terminal_no: Terminal number
            business_counter: Business counter
            report_scope: Report scope ("flash"=preliminary, "daily"=settlement)
            report_type: Report type
            business_date_from: Start date for date range (optional)
            business_date_to: End date for date range (optional)
            **kwargs: Further keyword arguments from the caller; not used by this report
            limit: Data retrieval limit
            page: Page number
            sort: Sort conditions

        Returns:
            Sales report document
        """
        extra_match, unbounded = scope_of(kwargs, business_counter)
        
        # Validate date range parameters: must be both-or-neither, and from <= to.
        # Reject half-specified ranges to prevent unbounded queries when only one bound is given.
        if bool(business_date_from) != bool(business_date_to):
            raise ValueError(
                "business_date_from and business_date_to must be provided together"
            )
        if business_date_from and business_date_to:
            if business_date_from > business_date_to:
                raise ValueError(
                    f"Invalid date range: business_date_from ({business_date_from}) "
                    f"is after business_date_to ({business_date_to})"
                )

        # The totals, the taxes and the payments are three aggregations over the
        # same transactions, so that none of them carries another's lines (#384).
        selection = dict(
            store_code=store_code,
            terminal_no=terminal_no,
            business_date=business_date,
            open_counter=open_counter,
            business_date_from=business_date_from,
            business_date_to=business_date_to,
        )
        pipeline = scope_pipeline(
            self._create_pipeline_for_sales_report(limit=limit, page=page, sort=sort, **selection),
            extra_match,
            unbounded,
        )
        tax_pipeline = scope_pipeline(self._create_pipeline_for_sales_taxes(**selection), extra_match, unbounded)
        payment_pipeline = scope_pipeline(self._create_pipeline_for_sales_payments(**selection), extra_match, unbounded)
        logger.info(f"Sales report pipeline: {pipeline}")
        logger.info(f"Sales report tax pipeline: {tax_pipeline}")
        logger.info(f"Sales report payment pipeline: {payment_pipeline}")

        # Retrieve data from transaction log collection using the pipelines
        tran_results = self._join_taxes_and_payments(
            await self.tran_repository.execute_pipeline(pipeline),
            await self.tran_repository.execute_pipeline(tax_pipeline),
            await self.tran_repository.execute_pipeline(payment_pipeline),
        )
        logger.info(f"Sales report results: {tran_results}")

        # Aggregate sales report data
        summarized_tran_result = self._summarize_sales_report(tran_results)
        logger.info(f"Summarized sales report: {summarized_tran_result}")

        # Create filter for retrieving data from cash in/out log collection
        # For date range reports, skip cash logs as they are session-specific
        if business_date_from and business_date_to:
            # Date range mode - no cash logs (similar to open/close logs)
            cash_results = SimpleNamespace(data=[])
        else:
            # Single date mode - retrieve cash logs normally
            filter = {
                "tenant_id": self.cash_in_out_log_repository.tenant_id,
                "store_code": store_code,
                "business_date": business_date,
            }
            if terminal_no is not None:
                filter["terminal_no"] = terminal_no
            if open_counter is not None:
                filter["open_counter"] = open_counter
            filter = scope_filter(filter, cash_scope_of(kwargs, business_counter))

            # Retrieve cash in/out logs (all of them for a settlement, #343)
            cash_results = await self.cash_in_out_log_repository.get_cash_in_out_logs(
                filter=filter, limit=0 if unbounded else limit, page=1 if unbounded else page, sort=sort
            )
            logger.info(f"Cash in/out log filter: {filter}")
            logger.info(f"Cash in/out log repository tenant_id: {self.cash_in_out_log_repository.tenant_id}")
            logger.info(f"Cash in/out log repository db name: {self.cash_in_out_log_repository.db.name}")
        
        logger.info(f"Cash in/out log results count: {len(cash_results.data)}")
        if cash_results.data:
            logger.info(
                f"Cash in/out log results: {[{'amount': c.amount, 'description': c.description, 'tenant_id': c.tenant_id} for c in cash_results.data]}"
            )
        cash_summary = self._summarize_cash_in_out_logs(cash_results.data)
        logger.info(f"Cash in/out log summary: {cash_summary}")

        # Retrieve open/close logs
        # For date range reports, skip open/close logs as they are session-specific
        if business_date_from and business_date_to:
            # Date range mode - no open/close logs
            open_close_results = SimpleNamespace(data=[])
        else:
            # Single date mode
            open_close_results = await self.open_close_log_repository.get_open_close_logs(
                store_code=store_code,
                business_date=business_date,
                terminal_no=terminal_no,
                open_counter=open_counter,
                limit=limit,
                page=page,
                sort=sort,
                extra_match=open_close_scope_of(kwargs, business_counter),
            )
        logger.debug(f"Open close log results: {open_close_results}")
        open_close_summary = self._summarize_open_close_logs(open_close_results.data)
        logger.info(f"Open close log summary: {open_close_summary}")

        # Aggregate payment amounts by cash
        cash_payments = self._summarize_payment(summarized_tran_result["payments"])
        logger.info(f"Payment amount summary by cash: {cash_payments}")

        # Create sales report document
        # Issue #85: Calculate components for net sales formula
        sales_gross = self._make_sales_gross(tran_results)
        returns = self._make_returns(tran_results)
        discount_for_lineitems = self._make_discount_for_lineitem(summarized_tran_result)
        discount_for_subtotal = self._make_discount_for_subtotal(summarized_tran_result)
        net_tax = self._make_net_tax(tran_results)

        return_doc = SalesReportDocument(
            tenant_id=self.tran_repository.tenant_id,
            store_code=store_code,
            store_name=store_code,  # HACK: Store name is not included in data model
            terminal_no=terminal_no,
            business_date=business_date if not business_date_from else None,
            business_date_from=business_date_from,
            business_date_to=business_date_to,
            open_counter=open_counter,
            business_counter=business_counter,
            report_scope=report_scope,
            report_type=report_type,
            sales_gross=sales_gross,
            sales_net=self._make_sales_net(
                sales_gross, returns, discount_for_lineitems, discount_for_subtotal, net_tax
            ),
            discount_for_lineitems=discount_for_lineitems,
            discount_for_subtotal=discount_for_subtotal,
            returns=returns,
            taxes=self._make_taxes(summarized_tran_result),
            payments=self._make_payments(summarized_tran_result),
            cash=self._make_cash(
                cash_summary, open_close_summary, cash_payments, summarized_tran_result["non_cash_change"]
            ),
            generate_date_time=get_app_time_str(),
            staff=None,  # HACK: Staff information is not included in data model
        )

        # Generate receipt text
        try:
            receipt_data = SalesReportReceiptData("Sales Report", 32).make_receipt_data(return_doc)
            return_doc.receipt_text = receipt_data.receipt_text
            return_doc.journal_text = receipt_data.journal_text
            logger.info(f"Sales report document created with receipt text")
        except Exception as e:
            logger.warning(f"Failed to generate receipt text: {e}")
            # Continue without receipt text
            return_doc.receipt_text = None
            return_doc.journal_text = None

        # `SalesReportDocument.staff` is a whole StaffMasterDocument, and its
        # `pin` is plain text. Every maker sets it to None today, so this
        # changes nothing now - it is here so that filling the field in (the
        # HACK comment above says someone means to) does not silently put a
        # pin into the log, the report database and the API response at once.
        logger.info(f"Sales report document: {mask_loggable(return_doc)}")
        return return_doc

    def _summarize_cash_in_out_logs(self, results: list[CashInOutLog]) -> dict[str, Any]:
        """
        Aggregate cash in/out logs

        Args:
            results: List of cash in/out logs

        Returns:
            Aggregated results of cash in/out logs
        """
        return summarize_cash_logs(cash.amount for cash in results)

    def _summarize_open_close_logs(self, results: list[OpenCloseLog]) -> dict[str, Any]:
        """
        Aggregate open/close logs

        The terminal accepts an open without a float and a close without a
        counted amount, so either can be missing from the log. Summing them
        as-is raised a TypeError and the report failed with a 500 for every
        request covering that session.

        A close that was not counted makes the counted amount None rather than
        zero. Zero would print a drawer that was counted and found empty, and a
        shortfall equal to the session's cash takings, neither of which anyone
        measured.

        Args:
            results: List of open/close logs

        Returns:
            Aggregated results of open/close logs. ``physical_amount`` is None
            when any close in the set was not counted.
        """
        opens = [oc for oc in results if oc.operation == "open" and oc.terminal_info is not None]
        closes = [oc for oc in results if oc.operation == "close"]

        initial_amount = sum([oc.terminal_info.initial_amount or 0 for oc in opens])

        uncounted = any(oc.terminal_info is None or oc.terminal_info.physical_amount is None for oc in closes)
        physical_amount = None if uncounted else sum([oc.terminal_info.physical_amount for oc in closes])

        return {"initial_amount": initial_amount, "physical_amount": physical_amount}

    def _summarize_payment(self, payments: list[dict[str, Any]]) -> dict[str, float]:
        """
        Aggregate payment information

        Args:
            payments: List of payment information

        Returns:
            Aggregated results of payment information (cash and cashless)
        """
        cash = cash_sales_of(payments)
        return {"cash": cash, "cashless": sum(p["amount"] for p in payments) - cash}

    def _create_match_for_sales_report(
        self,
        store_code: str,
        terminal_no: int,
        business_date: str,
        open_counter: int,
        business_date_from: str = None,
        business_date_to: str = None,
    ) -> dict[str, Any]:
        """
        Create the $match condition shared by the sales report's pipelines

        Args:
            store_code: Store code
            terminal_no: Terminal number
            business_date: Business date (single date or None for date range)
            open_counter: Open counter
            business_date_from: Start date for date range reports
            business_date_to: End date for date range reports

        Returns:
            MongoDB $match condition
        """
        match_dict = {
            "tenant_id": self.tran_repository.tenant_id,
            "store_code": store_code,
            "sales.is_cancelled": False,
        }

        # Add date filter
        if business_date_from and business_date_to:
            # Date range filter
            match_dict["business_date"] = {"$gte": business_date_from, "$lte": business_date_to}
        elif business_date:
            # Single date filter
            match_dict["business_date"] = business_date

        # Add optional keys
        if terminal_no is not None:
            match_dict["terminal_no"] = terminal_no

        if open_counter is not None:
            match_dict["open_counter"] = open_counter

        return match_dict

    @staticmethod
    def _sales_row_id(terminal_no: int) -> dict[str, str]:
        """
        The key of a row of the report: one row per transaction type

        business_date must NOT be in the key, otherwise period reports split
        into multiple rows per transaction_type, and _get_result_by_transaction_type
        only takes the first row. terminal_no is in it only when the report is
        for one terminal.

        Args:
            terminal_no: Terminal number, or None for a store report

        Returns:
            The $group _id, over the fields of a transaction
        """
        row_id = {
            "tenant_id": "$tenant_id",
            "store_code": "$store_code",
            "transaction_type": "$transaction_type",
        }
        if terminal_no is not None:
            row_id["terminal_no"] = "$terminal_no"
        return row_id

    @staticmethod
    def _regroup_id(row_id: dict[str, str]) -> dict[str, str]:
        """The row key again, read from the _id of a finer $group."""
        return {field: f"$_id.{field}" for field in row_id}

    @staticmethod
    def _transaction_taxes() -> dict[str, Any]:
        """
        A transaction's tax lines, each once

        Identical lines of one transaction count once, as they always have.
        A transaction without taxes gives an empty list.
        """
        return {
            "$setUnion": [
                {
                    "$ifNull": [
                        {
                            "$map": {
                                "input": "$taxes",
                                "as": "tax",
                                "in": {
                                    "tax_no": "$$tax.tax_no",
                                    "tax_code": "$$tax.tax_code",
                                    "tax_type": "$$tax.tax_type",
                                    "tax_name": "$$tax.tax_name",
                                    "tax_amount": "$$tax.tax_amount",
                                    "target_amount": "$$tax.target_amount",
                                    "target_quantity": "$$tax.target_quantity",
                                },
                            }
                        },
                        [],
                    ]
                }
            ]
        }

    @staticmethod
    def _non_cash_change(payment: str) -> dict[str, Any]:
        """
        The change a payment line other than cash gave (#358)

        A deposit above the amount is change only when the transaction gave change:
        a method that gives none keeps the excess on the line as deposit. The line
        that covers the balance is the last, so no transaction has both.

        Args:
            payment: The payment line, as an aggregation variable

        Returns:
            Aggregation expression: deposit minus amount, or 0
        """
        return {
            "$cond": [
                {
                    "$and": [
                        {"$ne": [f"{payment}.payment_code", CASH_PAYMENT_CODE]},
                        {"$gt": [{"$ifNull": ["$sales.change_amount", 0]}, 0]},
                    ]
                },
                {
                    "$max": [
                        0,
                        {
                            "$subtract": [
                                {"$ifNull": [f"{payment}.deposit_amount", 0]},
                                {"$ifNull": [f"{payment}.amount", 0]},
                            ]
                        },
                    ]
                },
                0,
            ]
        }

    def _transaction_payments(self) -> dict[str, Any]:
        """
        A transaction's payment lines, each once

        Identical lines of one transaction count once, as they always have.
        A transaction without payments gives an empty list.
        """
        return {
            "$setUnion": [
                {
                    "$ifNull": [
                        {
                            "$map": {
                                "input": "$payments",
                                "as": "payment",
                                "in": {
                                    "payment_no": "$$payment.payment_no",
                                    "payment_code": "$$payment.payment_code",
                                    "amount": "$$payment.amount",
                                    "non_cash_change": self._non_cash_change("$$payment"),
                                    "description": "$$payment.description",
                                    # Issue #311: the variant, the method's name at the time of the
                                    # sale, and when, so the newest name in the period is chosen
                                    "variant_code": "$$payment.variant_code",
                                    "builtin_description": "$$payment.builtin_description",
                                    "generate_date_time": "$generate_date_time",
                                },
                            }
                        },
                        [],
                    ]
                }
            ]
        }

    def _create_pipeline_for_sales_report(
        self,
        store_code: str,
        terminal_no: int,
        business_date: str,
        open_counter: int,
        limit: int,
        page: int,
        sort: list[tuple[str, int]],
        business_date_from: str = None,
        business_date_to: str = None,
    ) -> List[Dict[str, Any]]:
        """
        Create MongoDB pipeline for the sales report's totals, one row per transaction type

        The rows carry no taxes and no payments: those come from
        _create_pipeline_for_sales_taxes and _create_pipeline_for_sales_payments
        and are joined to the rows by _join_taxes_and_payments (#384).

        Args:
            store_code: Store code
            terminal_no: Terminal number
            business_date: Business date (single date or None for date range)
            open_counter: Open counter
            limit: Data retrieval limit
            page: Page number
            sort: Sort conditions
            business_date_from: Start date for date range reports
            business_date_to: End date for date range reports

        Returns:
            MongoDB pipeline
        """
        match_dict = self._create_match_for_sales_report(
            store_code, terminal_no, business_date, open_counter, business_date_from, business_date_to
        )

        # Every stored document is one transaction (#230), and nothing is
        # unwound here, so each transaction's amounts are taken once (#78).
        not_cancelled_line_items = {
            "$filter": {
                "input": "$line_items",
                "as": "li",
                "cond": {"$ne": ["$$li.is_cancelled", True]},
            }
        }
        project_dict = {
            "tenant_id": 1,
            "store_code": 1,
            "terminal_no": 1,
            "transaction_type": 1,
            "sales.total_amount": 1,
            "sales.total_amount_with_tax": 1,
            "sales.total_quantity": 1,
            "sales.change_amount": 1,
            "sales.total_discount_amount": 1,
            # Exclude cancelled line items from discount aggregations.
            # Cart sets line_items.is_cancelled=True on items removed before payment but does
            # NOT clear line_items.discounts / discounts_allocated. Cart's calc_subtotal_logic
            # excludes cancelled items from sales.total_discount_amount, so without this filter
            # the report-side line-item discount totals would over-count vs the cart-side total
            # and inflate _make_sales_net's subtraction (lowering salesNet incorrectly).
            "line_items_discount_amount": {
                "$sum": {
                    "$map": {
                        "input": not_cancelled_line_items,
                        "as": "item",
                        "in": {
                            "$sum": {
                                "$map": {
                                    "input": "$$item.discounts",
                                    "as": "discount",
                                    "in": "$$discount.discount_amount",
                                }
                            }
                        },
                    }
                }
            },
            "line_items_discount_count": {
                "$sum": {
                    "$map": {
                        "input": not_cancelled_line_items,
                        "as": "item",
                        "in": {"$size": {"$ifNull": ["$$item.discounts", []]}},
                    }
                }
            },
            "line_items_discount_quantity": {
                "$sum": {
                    "$map": {
                        "input": not_cancelled_line_items,
                        "as": "item",
                        "in": {
                            "$cond": {
                                "if": {"$gt": [{"$size": {"$ifNull": ["$$item.discounts", []]}}, 0]},
                                "then": {"$ifNull": ["$$item.quantity", 0]},
                                "else": 0,
                            }
                        },
                    }
                }
            },
            "sub_total_discount_amount": {
                "$sum": {"$map": {"input": "$subtotal_discounts", "as": "discount", "in": "$$discount.discount_amount"}}
            },
            "sub_total_discount_count": {"$size": {"$ifNull": ["$subtotal_discounts", []]}},
            "sub_total_discount_quantity": {
                "$sum": {
                    "$map": {
                        "input": not_cancelled_line_items,
                        "as": "item",
                        "in": {
                            "$cond": {
                                "if": {"$gt": [{"$size": {"$ifNull": ["$$item.discounts_allocated", []]}}, 0]},
                                "then": {"$ifNull": ["$$item.quantity", 0]},
                                "else": 0,
                            }
                        },
                    }
                }
            },
            # ISSUE #90 FIX: the tax is the sum of the transaction's tax lines, which
            # includes external + internal + exempt taxes (sales.tax_amount holds the
            # external tax only)
            "tax_amount": {
                "$reduce": {
                    "input": self._transaction_taxes(),
                    "initialValue": 0,
                    "in": {"$add": ["$$value", {"$ifNull": ["$$this.tax_amount", 0]}]},
                }
            },
            # A transaction type is reported only when at least one of its transactions
            # has a payments entry that is not an empty list. The report has always
            # worked this way (the payments were unwound without keeping empty lists),
            # and #384 keeps it so that no figure changes.
            "with_payment_lines": {"$cond": [{"$eq": [{"$size": {"$ifNull": ["$payments", [None]]}}, 0]}, 0, 1]},
        }

        row_id = self._sales_row_id(terminal_no)
        group_dict = {
            "_id": row_id,
            "total_amount": {"$sum": "$sales.total_amount"},
            "total_amount_with_tax": {"$sum": "$sales.total_amount_with_tax"},
            "total_tax_amount": {"$sum": "$tax_amount"},
            "total_quantity": {"$sum": "$sales.total_quantity"},
            "total_change_amount": {"$sum": "$sales.change_amount"},
            "total_discount_amount": {"$sum": "$sales.total_discount_amount"},
            "total_line_items_discount_amount": {"$sum": "$line_items_discount_amount"},
            "total_line_items_discount_count": {"$sum": "$line_items_discount_count"},
            "total_line_items_discount_quantity": {"$sum": "$line_items_discount_quantity"},
            "total_sub_total_discount_amount": {"$sum": "$sub_total_discount_amount"},
            "total_sub_total_discount_count": {"$sum": "$sub_total_discount_count"},
            "total_sub_total_discount_quantity": {"$sum": "$sub_total_discount_quantity"},
            "total_transaction_count": {"$sum": 1},
            "with_payment_lines": {"$max": "$with_payment_lines"},
        }

        pipeline = [
            {"$match": match_dict},
            {"$project": project_dict},
            {"$group": group_dict},
            {"$match": {"with_payment_lines": 1}},
            {"$project": {"with_payment_lines": 0}},
        ]

        # Add sort stage (if sort is specified)
        if sort:
            sort_dict = {field: direction for field, direction in sort}
            pipeline.append({"$sort": sort_dict})

        # Add pagination stage
        if page > 1:
            pipeline.append({"$skip": (page - 1) * limit})
        pipeline.append({"$limit": limit})

        return pipeline

    def _create_pipeline_for_sales_taxes(
        self,
        store_code: str,
        terminal_no: int,
        business_date: str,
        open_counter: int,
        business_date_from: str = None,
        business_date_to: str = None,
    ) -> List[Dict[str, Any]]:
        """
        Create MongoDB pipeline for the sales report's taxes, by tax code and name

        Each transaction's own tax lines are unwound, and nothing else, so the
        work grows with the number of tax lines (#384).

        Args:
            store_code: Store code
            terminal_no: Terminal number
            business_date: Business date (single date or None for date range)
            open_counter: Open counter
            business_date_from: Start date for date range reports
            business_date_to: End date for date range reports

        Returns:
            MongoDB pipeline giving, per row key, ``{"_id": <row key>, "taxes": [...]}``
        """
        match_dict = self._create_match_for_sales_report(
            store_code, terminal_no, business_date, open_counter, business_date_from, business_date_to
        )
        row_id = self._sales_row_id(terminal_no)
        return [
            {"$match": match_dict},
            {
                "$project": {
                    "tenant_id": 1,
                    "store_code": 1,
                    "terminal_no": 1,
                    "transaction_type": 1,
                    "taxes": self._transaction_taxes(),
                }
            },
            {"$unwind": "$taxes"},
            {
                "$group": {
                    "_id": {**row_id, "tax_code": "$taxes.tax_code", "tax_name": "$taxes.tax_name"},
                    "tax_amount": {"$sum": "$taxes.tax_amount"},
                    "target_amount": {"$sum": "$taxes.target_amount"},
                    "target_quantity": {"$sum": "$taxes.target_quantity"},
                }
            },
            {
                "$group": {
                    "_id": self._regroup_id(row_id),
                    "taxes": {
                        "$push": {
                            "tax_code": "$_id.tax_code",
                            "tax_name": "$_id.tax_name",
                            "tax_amount": "$tax_amount",
                            "target_amount": "$target_amount",
                            "target_quantity": "$target_quantity",
                        }
                    },
                }
            },
        ]

    def _create_pipeline_for_sales_payments(
        self,
        store_code: str,
        terminal_no: int,
        business_date: str,
        open_counter: int,
        business_date_from: str = None,
        business_date_to: str = None,
    ) -> List[Dict[str, Any]]:
        """
        Create MongoDB pipeline for the sales report's payments, by payment code and variant (#311)

        Each transaction's own payment lines are unwound, and nothing else, so
        the work grows with the number of payment lines (#384).

        Args:
            store_code: Store code
            terminal_no: Terminal number
            business_date: Business date (single date or None for date range)
            open_counter: Open counter
            business_date_from: Start date for date range reports
            business_date_to: End date for date range reports

        Returns:
            MongoDB pipeline giving, per row key, ``{"_id": <row key>, "payments": [...]}``
        """
        match_dict = self._create_match_for_sales_report(
            store_code, terminal_no, business_date, open_counter, business_date_from, business_date_to
        )
        row_id = self._sales_row_id(terminal_no)
        return [
            {"$match": match_dict},
            {
                "$project": {
                    "tenant_id": 1,
                    "store_code": 1,
                    "terminal_no": 1,
                    "transaction_type": 1,
                    "payments": self._transaction_payments(),
                }
            },
            {"$unwind": "$payments"},
            # Newest sale first, so $first below takes the newest name in the period
            # whatever order the groups come in (issue #311)
            {"$sort": {"payments.generate_date_time": -1}},
            {
                "$group": {
                    "_id": {
                        **row_id,
                        "payment_code": "$payments.payment_code",
                        "variant_code": "$payments.variant_code",
                    },
                    "amount": {"$sum": "$payments.amount"},
                    "non_cash_change": {"$sum": "$payments.non_cash_change"},
                    "count": {"$sum": 1},
                    "variant_name": {"$first": "$payments.description"},
                    "description": {"$first": {"$ifNull": ["$payments.builtin_description", "$payments.description"]}},
                    "latest_date_time": {"$first": "$payments.generate_date_time"},
                }
            },
            {
                "$group": {
                    "_id": self._regroup_id(row_id),
                    "payments": {
                        "$push": {
                            "payment_code": "$_id.payment_code",
                            "variant_code": "$_id.variant_code",
                            "description": "$description",
                            "variant_name": "$variant_name",
                            "latest_date_time": "$latest_date_time",
                            "amount": "$amount",
                            "non_cash_change": "$non_cash_change",
                            "count": "$count",
                        }
                    },
                }
            },
        ]

    @staticmethod
    def _join_taxes_and_payments(rows: list[dict], tax_rows: list[dict], payment_rows: list[dict]) -> list[dict]:
        """
        Give each row of totals its taxes and its payments (#384)

        Args:
            rows: Rows of _create_pipeline_for_sales_report, one per transaction type
            tax_rows: Rows of _create_pipeline_for_sales_taxes
            payment_rows: Rows of _create_pipeline_for_sales_payments

        Returns:
            The rows, in their order, each with ``taxes`` and ``payments`` (empty
            lists when the row's transactions had none)
        """

        def key(row: dict) -> tuple:
            return tuple(sorted(row["_id"].items()))

        taxes = {key(row): row["taxes"] for row in tax_rows}
        payments = {key(row): row["payments"] for row in payment_rows}
        for row in rows:
            row["taxes"] = taxes.get(key(row), [])
            row["payments"] = payments.get(key(row), [])
        return rows

    def _summarize_sales_report(self, results: list[dict]) -> dict[str, Any]:
        """
        Aggregate sales report results

        Args:
            results: Sales report retrieval results

        Returns:
            Aggregated sales report results
        """

        # Define default dictionary
        total = {
            "total_amount": 0,
            "total_amount_with_tax": 0,
            "total_tax_amount": 0,
            "total_quantity": 0,
            "total_change_amount": 0,
            "non_cash_change": 0,
            "total_discount_amount": 0,
            "total_transaction_count": 0,
            "total_line_items_discount_amount": 0,
            "total_line_items_discount_count": 0,
            "total_line_items_discount_quantity": 0,
            "total_sub_total_discount_amount": 0,
            "total_sub_total_discount_count": 0,
            "total_sub_total_discount_quantity": 0,
            "taxes": [],
            "payments": [],
        }

        for result in results:
            transaction_type = result["_id"]["transaction_type"]
            logger.debug(f"Summarize sales report Transaction type: {transaction_type}")
            logger.debug(f"Summarize sales report: result -> {result}")
            factor = self._return_factor(transaction_type)
            total["total_amount"] += result["total_amount"] * factor
            total["total_amount_with_tax"] += result["total_amount_with_tax"] * factor
            total["total_tax_amount"] += result["total_tax_amount"] * factor
            total["total_quantity"] += result["total_quantity"] * factor
            total["total_change_amount"] += result["total_change_amount"] * factor
            total["total_discount_amount"] += result["total_discount_amount"] * factor
            total["total_transaction_count"] += result["total_transaction_count"] * factor
            # Discounts count on the sales side only:
            # - NormalSales (101): add the discount (factor=+1)
            # - VoidSales (201): subtract it (factor=-1, cancels the original sale's discount)
            # - ReturnSales (102) and VoidReturn (202): leave it alone. The returned amount
            #   is already net of the discount, so subtracting the discount again would
            #   inflate sales_net by the returned transaction's discount.
            if transaction_type not in [TransactionType.ReturnSales.value, TransactionType.VoidReturn.value]:
                total["total_line_items_discount_amount"] += result["total_line_items_discount_amount"] * factor
                total["total_line_items_discount_count"] += result["total_line_items_discount_count"] * factor
                total["total_line_items_discount_quantity"] += result["total_line_items_discount_quantity"] * factor
                total["total_sub_total_discount_amount"] += result["total_sub_total_discount_amount"] * factor
                total["total_sub_total_discount_count"] += result["total_sub_total_discount_count"] * factor
                total["total_sub_total_discount_quantity"] += result["total_sub_total_discount_quantity"] * factor

            # Aggregate tax amounts
            for tax in result["taxes"]:
                tax_code = tax.get("tax_code")
                tax_name = tax.get("tax_name")
                # Skip if tax_code is None (e.g., empty taxes array)
                if tax_code is None:
                    continue
                tax_amount = tax.get("tax_amount", 0) * factor
                target_amount = tax.get("target_amount", 0) * factor
                target_quantity = tax.get("target_quantity", 0) * factor
                tax_dict = next((tax for tax in total["taxes"] if tax.get("tax_code") == tax_code), None)
                if tax_dict is None:
                    total["taxes"].append(
                        {
                            "tax_code": tax_code,
                            "tax_name": tax_name,
                            "tax_amount": tax_amount,
                            "target_amount": target_amount,
                            "target_quantity": target_quantity,
                        }
                    )
                else:
                    tax_dict["tax_amount"] += tax_amount
                    tax_dict["target_amount"] += target_amount
                    tax_dict["target_quantity"] += target_quantity

            # Aggregate payment methods, each with its breakdown by variant (issue #311)
            for payment in result["payments"]:
                payment_code = payment.get("payment_code")
                # Skip if payment_code is None (e.g., empty payments array)
                if payment_code is None:
                    continue
                add_payment_with_variant(total["payments"], payment, factor)
                total["non_cash_change"] += payment.get("non_cash_change", 0) * factor
            logger.debug(f"Summarize sales report: total -> {total}")
        return total

    def _make_sales_gross(self, results: list[dict]) -> dict[str, Any]:
        """
        Create gross sales information (tax-inclusive amount after discount + discount amount)

        Formula: 総売上 = 値引後の税込金額 + 値引額
        This works for both external tax (外税) and internal tax (内税).

        Args:
            results: Sales report retrieval results

        Returns:
            Gross sales information (tax-inclusive amount before discounts)
        """

        normal_sales = self._get_result_by_transaction_type(results, TransactionType.NormalSales.value)
        void_sales = self._get_result_by_transaction_type(results, TransactionType.VoidSales.value)

        if normal_sales is None:
            normal_sales = {"total_amount_with_tax": 0, "total_discount_amount": 0, "total_quantity": 0, "total_transaction_count": 0}

        if void_sales is None:
            void_sales = {"total_amount_with_tax": 0, "total_discount_amount": 0, "total_quantity": 0, "total_transaction_count": 0}

        # Sales Gross = Tax-inclusive amount after discount + Discounts (to get amount before discounts)
        # Issue #85: Changed from total_amount to total_amount_with_tax
        normal_gross = normal_sales["total_amount_with_tax"] + normal_sales.get("total_discount_amount", 0)
        void_gross = void_sales["total_amount_with_tax"] + void_sales.get("total_discount_amount", 0)

        return_dict = {
            "amount": normal_gross - void_gross,
            "quantity": normal_sales["total_quantity"] - void_sales["total_quantity"],
            "count": normal_sales["total_transaction_count"] - void_sales["total_transaction_count"],
        }
        logger.debug(f"Sales gross: {return_dict}")
        return return_dict

    def _make_sales_net(
        self,
        sales_gross: dict[str, Any],
        returns: dict[str, Any],
        discount_lineitem: dict[str, Any],
        discount_subtotal: dict[str, Any],
        net_tax: float,
    ) -> dict[str, Any]:
        """
        Calculate net sales using the formula:
        純売上 = 総売上 - 返品 - 値引 - 税額

        Formula: 純売上 = 総売上 - 返品 - 明細値引 - 小計値引 - 税額
        This works for both external tax (外税) and internal tax (内税).

        Args:
            sales_gross: Gross sales information
            returns: Returns information
            discount_lineitem: Line item discount information
            discount_subtotal: Subtotal discount information
            net_tax: Net tax amount (sales tax - returns tax)

        Returns:
            Net sales information
        """

        # Issue #85: Implement the correct formula
        net_amount = (
            sales_gross["amount"]
            - returns["amount"]
            - discount_lineitem["amount"]
            - discount_subtotal["amount"]
            - net_tax
        )

        # Quantity: sales quantity - returns quantity
        net_quantity = sales_gross["quantity"] - returns["quantity"]

        # Count: sales count - returns count
        net_count = sales_gross["count"] - returns["count"]

        return_dict = {
            "amount": net_amount,
            "quantity": net_quantity,
            "count": net_count,
        }
        logger.debug(
            f"Sales net calculation: "
            f"sales_gross={sales_gross['amount']}, "
            f"returns={returns['amount']}, "
            f"discount_lineitem={discount_lineitem['amount']}, "
            f"discount_subtotal={discount_subtotal['amount']}, "
            f"net_tax={net_tax}, "
            f"result={return_dict}"
        )
        return return_dict

    def _make_discount_for_lineitem(self, summarized_result: dict[str, Any]) -> dict[str, Any]:
        """
        Create line item discount information

        Args:
            summarized_result: Aggregated sales report results

        Returns:
            Line item discount information
        """

        return_dict = {
            "amount": summarized_result["total_line_items_discount_amount"],
            "quantity": summarized_result["total_line_items_discount_quantity"],
            "count": summarized_result["total_line_items_discount_count"],
        }
        logger.debug(f"Discount for line item: {return_dict}")
        return return_dict

    def _make_discount_for_subtotal(self, summarized_result: dict[str, Any]) -> dict[str, Any]:
        """
        Create subtotal discount information

        Args:
            summarized_result: Aggregated sales report results

        Returns:
            Subtotal discount information
        """

        return_dict = {
            "amount": summarized_result["total_sub_total_discount_amount"],
            "quantity": summarized_result["total_sub_total_discount_quantity"],
            "count": summarized_result["total_sub_total_discount_count"],
        }
        logger.debug(f"Discount for subtotal: {return_dict}")
        return return_dict

    def _make_returns(self, results: list[dict]) -> dict[str, Any]:
        """
        Create return information (tax-inclusive amount)

        Formula: 返品 = 税込金額
        This works for both external tax (外税) and internal tax (内税).

        Args:
            results: Sales report retrieval results

        Returns:
            Return information
        """

        return_sales = self._get_result_by_transaction_type(results, TransactionType.ReturnSales.value)
        void_return = self._get_result_by_transaction_type(results, TransactionType.VoidReturn.value)

        if return_sales is None:
            return_sales = {"total_amount_with_tax": 0, "total_quantity": 0, "total_transaction_count": 0}

        if void_return is None:
            void_return = {"total_amount_with_tax": 0, "total_quantity": 0, "total_transaction_count": 0}

        # Issue #85: Changed from total_amount to total_amount_with_tax
        return_dict = {
            "amount": return_sales["total_amount_with_tax"] - void_return["total_amount_with_tax"],
            "quantity": return_sales["total_quantity"] - void_return["total_quantity"],
            "count": return_sales["total_transaction_count"] - void_return["total_transaction_count"],
        }
        logger.debug(f"Returns: {return_dict}")
        return return_dict

    def _make_taxes(self, summarized_result: dict[str, Any]) -> list[dict[str, Any]]:
        """
        Create tax information

        Args:
            summarized_result: Aggregated sales report results

        Returns:
            List of tax information
        """

        taxes = summarized_result.get("taxes", [])
        return_list = [
            {
                "tax_code": tax.get("tax_code"),
                "tax_type": tax.get("tax_type"),
                "tax_name": tax.get("tax_name"),
                "tax_amount": tax.get("tax_amount", 0),
                "target_amount": tax.get("target_amount", 0),
                "target_quantity": tax.get("target_quantity", 0),
            }
            for tax in taxes
            if tax.get("tax_code") is not None  # Filter out null tax_code (e.g., empty taxes array)
        ]
        logger.debug(f"Taxes: {return_list}")
        return return_list

    def _make_net_tax(self, results: list[dict]) -> float:
        """
        Calculate net tax amount (sales tax - returns tax)

        Formula: 税額 = 売上の税額 - 返品の税額

        ISSUE #90 FIX: Now correctly includes ALL tax types (external + internal + exempt)
        Previously only included external tax due to using sales.tax_amount field.
        Now uses total_tax_amount calculated from taxes array in aggregation pipeline.

        Args:
            results: Sales report retrieval results

        Returns:
            Net tax amount (can be negative if returns exceed sales)
        """

        # Get sales transactions
        normal_sales = self._get_result_by_transaction_type(results, TransactionType.NormalSales.value)
        void_sales = self._get_result_by_transaction_type(results, TransactionType.VoidSales.value)

        # Get return transactions
        return_sales = self._get_result_by_transaction_type(results, TransactionType.ReturnSales.value)
        void_return = self._get_result_by_transaction_type(results, TransactionType.VoidReturn.value)

        # Calculate sales tax (NormalSales - VoidSales)
        sales_tax = 0.0
        if normal_sales:
            sales_tax += normal_sales.get("total_tax_amount", 0)
        if void_sales:
            sales_tax -= void_sales.get("total_tax_amount", 0)

        # Calculate returns tax (ReturnSales - VoidReturn)
        returns_tax = 0.0
        if return_sales:
            returns_tax += return_sales.get("total_tax_amount", 0)
        if void_return:
            returns_tax -= void_return.get("total_tax_amount", 0)

        # Net tax = sales tax - returns tax
        net_tax = sales_tax - returns_tax

        logger.debug(f"Net tax calculation: sales_tax={sales_tax}, returns_tax={returns_tax}, net_tax={net_tax}")
        return net_tax

    def _make_payments(self, summarized_result: dict[str, Any]) -> list[dict[str, Any]]:
        """
        Create payment method information

        Args:
            summarized_result: Aggregated sales report results

        Returns:
            List of payment method information
        """

        payments = summarized_result.get("payments", [])
        return_list = [
            {
                "payment_code": payment.get("payment_code"),
                "payment_name": payment.get("description"),
                "amount": payment.get("amount", 0),
                "count": payment.get("count", 0),
                "variants": sort_variant_breakdown(
                    [
                        {
                            "variant_code": variant.get("variant_code"),
                            "variant_name": variant.get("variant_name"),
                            "amount": variant.get("amount", 0),
                            "count": variant.get("count", 0),
                        }
                        for variant in payment.get("variants", [])
                    ]
                ),
            }
            for payment in payments
            if payment.get("payment_code") is not None  # Filter out null payment_code (e.g., empty payments array)
        ]
        logger.debug(f"Payments: {return_list}")
        return return_list

    def _make_cash(
        self,
        cash_summary: dict[str, Any],
        open_close_summary: dict[str, Any],
        payment_summary: dict[str, Any],
        non_cash_change: float = 0.0,
    ) -> dict[str, Any]:
        """
        Create cash information

        Args:
            cash_summary: Aggregated results of cash in/out logs
            open_close_summary: Aggregated results of open/close logs
            payment_summary: Aggregated results of payment methods
            non_cash_change: Net change given by payment methods other than cash

        Returns:
            Cash information
        """

        # The one formula, shared with the settlement record (#343).
        expected = expected_cash(payment_summary["cash"], cash_summary, non_cash_change)
        physical_amount = open_close_summary["physical_amount"]

        return {
            "logical_amount": expected["total"],
            "non_cash_change": non_cash_change,
            "physical_amount": physical_amount,
            "difference_amount": cash_difference(physical_amount, expected["total"]),
            "cash_in": expected["cash_in"],
            "cash_out": expected["cash_out"],
        }

    def _get_result_by_transaction_type(self, results: list[dict], transaction_type: int) -> dict[str, Any]:
        """
        Retrieve results based on transaction type

        Args:
            results: Sales report retrieval results
            transaction_type: Transaction type

        Returns:
            Results matching the transaction type, or None if not found
        """
        return next((result for result in results if result["_id"]["transaction_type"] == transaction_type), None)

    def _return_factor(self, transaction_type: int) -> int:
        """
        Return the factor for aggregation based on transaction type
        Normal transactions and void returns are 1, return transactions and void sales are -1

        Args:
            transaction_type: Transaction type

        Returns:
            Aggregation factor (1 or -1)

        Raises:
            ValueError: If an invalid transaction type is specified
        """
        match transaction_type:
            case TransactionType.NormalSales.value | TransactionType.VoidReturn.value:
                logger.debug(f"Transaction type: {transaction_type} Factor: 1")
                return 1
            case TransactionType.ReturnSales.value | TransactionType.VoidSales.value:
                logger.debug(f"Transaction type: {transaction_type} Factor: -1")
                return -1
            case _:
                logger.error(f"Invalid transaction type: {transaction_type}")
                raise ValueError(f"Invalid transaction type: {transaction_type}")
