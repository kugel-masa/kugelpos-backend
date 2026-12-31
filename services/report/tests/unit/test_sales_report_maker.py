# Copyright 2026 masa@kugel
"""Unit tests for sales report aggregation logic.

`SalesReportMaker` is the largest plugin in the report service (~1100
lines, 80+ branches). It runs MongoDB aggregation pipelines and then
post-processes the results into the report shape exposed via
`/api/v1/.../reports?report_type=sales`.

Pipeline construction is hard to assert without a live mongo, but the
post-processing methods (`_summarize_sales_report`, `_make_sales_gross`,
`_make_sales_net`, `_make_returns`, `_return_factor`) are pure
functions over dicts. Bugs here mean wrong totals on customer-facing
reports — this is exactly issue #107 / #85 territory.
"""
from unittest.mock import AsyncMock

import pytest

from app.enums.transaction_type import TransactionType
from app.services.plugins.sales_report_maker import SalesReportMaker


def _maker() -> SalesReportMaker:
    """Build a maker with mocked repositories. Pure post-processing
    methods don't touch them."""
    return SalesReportMaker(
        tran_repository=AsyncMock(),
        cash_in_out_log_repository=AsyncMock(),
        open_close_log_repository=AsyncMock(),
    )


# ---------------------------------------------------------------------------
# _return_factor — sign convention for transaction types
# ---------------------------------------------------------------------------


class TestReturnFactor:
    def test_normal_sales_factor_is_1(self):
        assert _maker()._return_factor(TransactionType.NormalSales.value) == 1

    def test_void_return_factor_is_1(self):
        """A void of a return cancels the return → adds back. factor=+1."""
        assert _maker()._return_factor(TransactionType.VoidReturn.value) == 1

    def test_return_sales_factor_is_minus_1(self):
        """Customer return subtracts from totals. factor=-1."""
        assert _maker()._return_factor(TransactionType.ReturnSales.value) == -1

    def test_void_sales_factor_is_minus_1(self):
        """A void of a normal sale cancels the sale → subtracts. factor=-1."""
        assert _maker()._return_factor(TransactionType.VoidSales.value) == -1


# ---------------------------------------------------------------------------
# _make_sales_gross — gross = (normal sales' tax-incl + discounts) - voids
# ---------------------------------------------------------------------------


def _normal_result(amount=1000.0, discount=100.0, qty=2, count=1):
    """Mongo aggregation result row for NormalSales."""
    return {
        "_id": {"transaction_type": TransactionType.NormalSales.value},
        "total_amount_with_tax": amount,
        "total_discount_amount": discount,
        "total_quantity": qty,
        "total_transaction_count": count,
    }


def _void_sales_result(amount=0.0, discount=0.0, qty=0, count=0):
    return {
        "_id": {"transaction_type": TransactionType.VoidSales.value},
        "total_amount_with_tax": amount,
        "total_discount_amount": discount,
        "total_quantity": qty,
        "total_transaction_count": count,
    }


def _return_sales_result(amount=0.0, qty=0, count=0):
    return {
        "_id": {"transaction_type": TransactionType.ReturnSales.value},
        "total_amount_with_tax": amount,
        "total_quantity": qty,
        "total_transaction_count": count,
    }


def _void_return_result(amount=0.0, qty=0, count=0):
    return {
        "_id": {"transaction_type": TransactionType.VoidReturn.value},
        "total_amount_with_tax": amount,
        "total_quantity": qty,
        "total_transaction_count": count,
    }


class TestMakeSalesGross:
    def test_normal_sales_only(self):
        """1000 yen tax-incl + 100 yen discount = 1100 yen gross."""
        results = [_normal_result(amount=1000.0, discount=100.0, qty=2, count=1)]
        gross = _maker()._make_sales_gross(results)
        assert gross["amount"] == 1100.0
        assert gross["quantity"] == 2
        assert gross["count"] == 1

    def test_void_sales_subtracts_from_gross(self):
        """A void cancels its original sale: gross excludes the voided amount."""
        results = [
            _normal_result(amount=1000.0, discount=100.0, qty=2, count=1),
            _void_sales_result(amount=500.0, discount=50.0, qty=1, count=1),
        ]
        gross = _maker()._make_sales_gross(results)
        # normal_gross (1100) - void_gross (550) = 550
        assert gross["amount"] == 550.0
        assert gross["quantity"] == 1
        assert gross["count"] == 0

    def test_no_normal_sales_yields_zeroes(self):
        """An empty/no-NormalSales result set gives a zeroed-out gross."""
        gross = _maker()._make_sales_gross([])
        assert gross["amount"] == 0
        assert gross["quantity"] == 0
        assert gross["count"] == 0


# ---------------------------------------------------------------------------
# _make_returns — returns = ReturnSales - VoidReturn
# ---------------------------------------------------------------------------


class TestMakeReturns:
    def test_returns_sums_to_zero_when_void_return_cancels(self):
        results = [
            _return_sales_result(amount=500.0, qty=1, count=1),
            _void_return_result(amount=500.0, qty=1, count=1),
        ]
        ret = _maker()._make_returns(results)
        assert ret["amount"] == 0.0
        assert ret["quantity"] == 0
        assert ret["count"] == 0

    def test_only_returns_present(self):
        results = [_return_sales_result(amount=300.0, qty=2, count=1)]
        ret = _maker()._make_returns(results)
        assert ret["amount"] == 300.0
        assert ret["quantity"] == 2
        assert ret["count"] == 1

    def test_no_data_yields_zero(self):
        ret = _maker()._make_returns([])
        assert ret == {"amount": 0, "quantity": 0, "count": 0}


# ---------------------------------------------------------------------------
# _make_sales_net — net = gross - returns - line-discount - subtotal-discount - tax
# ---------------------------------------------------------------------------


class TestMakeSalesNet:
    def test_simple_net_calculation(self):
        """gross 1100 - returns 0 - line_disc 100 - subtotal_disc 0 - tax 100 = 900."""
        net = _maker()._make_sales_net(
            sales_gross={"amount": 1100.0, "quantity": 5, "count": 2},
            returns={"amount": 0.0, "quantity": 0, "count": 0},
            discount_lineitem={"amount": 100.0},
            discount_subtotal={"amount": 0.0},
            net_tax=100.0,
        )
        assert net["amount"] == 900.0
        assert net["quantity"] == 5
        assert net["count"] == 2

    def test_returns_subtract_from_net(self):
        """If a return came back, net is gross - returns - all discounts - tax."""
        net = _maker()._make_sales_net(
            sales_gross={"amount": 1000.0, "quantity": 5, "count": 2},
            returns={"amount": 200.0, "quantity": 1, "count": 1},
            discount_lineitem={"amount": 0.0},
            discount_subtotal={"amount": 0.0},
            net_tax=80.0,
        )
        # 1000 - 200 - 80 = 720
        assert net["amount"] == 720.0
        # quantity: 5 sold - 1 returned = 4
        assert net["quantity"] == 4
        # count: 2 sales - 1 return = 1
        assert net["count"] == 1


# ---------------------------------------------------------------------------
# _summarize_sales_report — aggregation across transaction types using factors
# ---------------------------------------------------------------------------


def _make_summable(transaction_type: int, **fields):
    """Build a result row with all the fields _summarize_sales_report reads."""
    base = {
        "_id": {"transaction_type": transaction_type},
        "total_amount": 0,
        "total_amount_with_tax": 0,
        "total_tax_amount": 0,
        "total_quantity": 0,
        "total_change_amount": 0,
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
    base.update(fields)
    return base


class TestSummarizeSalesReport:
    def test_void_sales_subtract_from_summary(self):
        """Void sales contribute with factor -1, cancelling normal sales."""
        results = [
            _make_summable(TransactionType.NormalSales.value, total_amount_with_tax=1000.0,
                          total_quantity=5, total_transaction_count=2),
            _make_summable(TransactionType.VoidSales.value, total_amount_with_tax=400.0,
                          total_quantity=2, total_transaction_count=1),
        ]
        s = _maker()._summarize_sales_report(results)
        # 1000 (factor=1) + 400 (factor=-1) = 600
        assert s["total_amount_with_tax"] == 600.0
        assert s["total_quantity"] == 3
        assert s["total_transaction_count"] == 1

    def test_taxes_aggregated_by_code(self):
        """Multiple results with the same tax_code combine into one entry."""
        results = [
            _make_summable(
                TransactionType.NormalSales.value,
                taxes=[
                    {"tax_code": "01", "tax_name": "10%", "tax_amount": 100.0,
                     "target_amount": 1000.0, "target_quantity": 5},
                    {"tax_code": "11", "tax_name": "8%", "tax_amount": 40.0,
                     "target_amount": 500.0, "target_quantity": 2},
                ],
            ),
        ]
        s = _maker()._summarize_sales_report(results)
        by_code = {t["tax_code"]: t for t in s["taxes"]}
        assert by_code["01"]["tax_amount"] == 100.0
        assert by_code["11"]["tax_amount"] == 40.0

    def test_empty_taxes_array_skipped(self):
        """A result row with no real tax_code (the empty-aggregate case
        from `$group` with no $unwind hits) does not pollute the output."""
        results = [
            _make_summable(
                TransactionType.NormalSales.value,
                taxes=[{"tax_code": None, "tax_name": None, "tax_amount": 0,
                        "target_amount": 0, "target_quantity": 0}],
            ),
        ]
        s = _maker()._summarize_sales_report(results)
        assert s["taxes"] == []


# ---------------------------------------------------------------------------
# _summarize_open_close_logs / _make_cash — a drawer nobody counted
# ---------------------------------------------------------------------------
#
# The terminal accepts an open without a float and a close without a counted
# amount. Summing them as-is raised a TypeError, so every sales report covering
# such a session failed with a 500.


def _open_close(operation: str, initial_amount=None, physical_amount=None, with_info: bool = True):
    from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument

    from app.models.documents.open_close_log import OpenCloseLog

    info = (
        TerminalInfoDocument(initial_amount=initial_amount, physical_amount=physical_amount) if with_info else None
    )
    return OpenCloseLog(operation=operation, terminal_info=info)


_CASH_SUMMARY = {"cash_in_amount": 1000, "cash_in_count": 1, "cash_out_amount": -500, "cash_out_count": 1}


class TestSummarizeOpenCloseLogs:
    def test_counted_closes_are_summed(self):
        summary = _maker()._summarize_open_close_logs(
            [
                _open_close("open", initial_amount=10000),
                _open_close("close", physical_amount=12000),
                _open_close("open", initial_amount=5000),
                _open_close("close", physical_amount=3000),
            ]
        )
        assert summary == {"initial_amount": 15000, "physical_amount": 15000}

    def test_an_uncounted_close_makes_the_counted_amount_unknown(self):
        summary = _maker()._summarize_open_close_logs(
            [
                _open_close("open", initial_amount=10000),
                _open_close("close", physical_amount=12000),
                _open_close("open", initial_amount=5000),
                _open_close("close", physical_amount=None),
            ]
        )
        assert summary["physical_amount"] is None
        assert summary["initial_amount"] == 15000

    def test_a_close_without_terminal_info_is_uncounted(self):
        summary = _maker()._summarize_open_close_logs([_open_close("close", with_info=False)])
        assert summary["physical_amount"] is None

    def test_an_open_without_a_float_counts_as_zero(self):
        summary = _maker()._summarize_open_close_logs(
            [
                _open_close("open", initial_amount=None),
                _open_close("open", with_info=False),
                _open_close("open", initial_amount=3000),
            ]
        )
        assert summary["initial_amount"] == 3000

    def test_no_logs_keeps_the_previous_zero(self):
        # Date-range reports pass no open/close logs at all.
        assert _maker()._summarize_open_close_logs([]) == {"initial_amount": 0, "physical_amount": 0}


class TestMakeCash:
    def test_difference_is_counted_minus_expected(self):
        cash = _maker()._make_cash(
            _CASH_SUMMARY, {"initial_amount": 0, "physical_amount": 2000}, {"cash": 1000}
        )
        assert cash["logical_amount"] == 1500
        assert cash["physical_amount"] == 2000
        assert cash["difference_amount"] == 500

    def test_uncounted_drawer_has_no_difference(self):
        cash = _maker()._make_cash(
            _CASH_SUMMARY, {"initial_amount": 0, "physical_amount": None}, {"cash": 1000}
        )
        assert cash["logical_amount"] == 1500
        assert cash["physical_amount"] is None
        assert cash["difference_amount"] is None


def _sales_report(physical_amount, difference_amount):
    from app.models.documents.sales_report_document import SalesReportDocument

    zero = {"amount": 0, "quantity": 0, "count": 0}
    return SalesReportDocument(
        tenant_id="T0001",
        store_code="S0001",
        store_name="Store",
        terminal_no=1,
        business_date="20261029",
        report_scope="daily",
        report_type="sales",
        sales_gross=zero,
        sales_net=zero,
        discount_for_lineitems=zero,
        discount_for_subtotal=zero,
        returns=zero,
        taxes=[],
        payments=[],
        cash={
            "logical_amount": 1500,
            "physical_amount": physical_amount,
            "difference_amount": difference_amount,
            "cash_in": {"amount": 1000, "count": 1},
            "cash_out": {"amount": -500, "count": 1},
        },
        generate_date_time="2026-10-29T20:00:00",
    )


def _receipt_body_text(report) -> list[str]:
    from kugel_common.receipt.receipt_data_model import Page

    from app.services.plugins.sales_report_receipt_data import SalesReportReceiptData

    page = Page()
    SalesReportReceiptData("sales").make_receipt_body(report, page)
    texts = []
    for line in page.lines:
        columns = getattr(line, "columns", None)
        texts.append(" ".join(c.value for c in columns) if columns else getattr(line, "value", ""))
    return texts


class TestSalesReportReceiptCash:
    def test_counted_drawer_prints_all_three_lines(self):
        texts = _receipt_body_text(_sales_report(2000, 500))
        assert any("ドロア内現金" in t for t in texts)
        assert any("あるべき現金" in t for t in texts)
        assert any("過不足" in t for t in texts)

    def test_uncounted_drawer_prints_only_the_expected_amount(self):
        texts = _receipt_body_text(_sales_report(None, None))
        assert not any("ドロア内現金" in t for t in texts)
        assert any("あるべき現金" in t for t in texts)
        assert not any("過不足" in t for t in texts)


class TestSalesReportReceiptTaxLine:
    """The tax line prints the negated tax total. On a day whose taxes summed to
    exactly 0.0 - everything returned, or only exempt items sold - it printed
    "税額 -0円"."""

    @staticmethod
    def _tax_line(tax_amounts):
        from app.models.documents.sales_report_document import TaxReportTemplate

        report = _sales_report(2000, 500)
        report.taxes = [
            TaxReportTemplate(tax_name=f"tax{i}", tax_amount=amount, target_amount=0, target_quantity=0)
            for i, amount in enumerate(tax_amounts)
        ]
        return next(t for t in _receipt_body_text(report) if "税額" in t)

    def test_a_day_whose_taxes_sum_to_zero_prints_zero(self):
        line = self._tax_line([10.0, -10.0])
        assert "-0円" not in line
        assert line.endswith("0円")

    def test_a_day_with_tax_still_prints_it_negated(self):
        assert self._tax_line([100.0]).endswith("-100円")


# ---------------------------------------------------------------------------
# Payments by method with a breakdown by variant (issue #311)
# ---------------------------------------------------------------------------


def _summary_row(transaction_type, payments):
    """A full aggregation row as _summarize_sales_report reads it."""
    row = {
        "_id": {"transaction_type": transaction_type},
        "taxes": [],
        "payments": payments,
    }
    for key in (
        "total_amount",
        "total_amount_with_tax",
        "total_tax_amount",
        "total_quantity",
        "total_change_amount",
        "total_discount_amount",
        "total_transaction_count",
        "total_line_items_discount_amount",
        "total_line_items_discount_count",
        "total_line_items_discount_quantity",
        "total_sub_total_discount_amount",
        "total_sub_total_discount_count",
        "total_sub_total_discount_quantity",
    ):
        row[key] = 0
    return row


def _pay(code, variant, amount, count, name, method_name, when="2026-11-01T10:00:00"):
    return {
        "payment_code": code,
        "variant_code": variant,
        "description": method_name,
        "variant_name": name,
        "latest_date_time": when,
        "amount": amount,
        "count": count,
    }


class TestPaymentVariantBreakdown:
    def test_a_method_is_one_row_with_its_variants_beneath(self):
        maker = _maker()
        summary = maker._summarize_sales_report(
            [
                _summary_row(
                    TransactionType.NormalSales.value,
                    [
                        _pay("11", "VISA", 1000.0, 1, "VISA", "Cashless"),
                        _pay("11", "PAYPAY", 2500.0, 2, "PayPay", "Cashless"),
                        _pay("01", None, 500.0, 1, "Cash", "Cash"),
                    ],
                )
            ]
        )

        payments = maker._make_payments(summary)

        cashless = next(p for p in payments if p["payment_code"] == "11")
        assert (cashless["payment_name"], cashless["amount"], cashless["count"]) == ("Cashless", 3500.0, 3)
        assert [(v["variant_code"], v["variant_name"], v["amount"], v["count"]) for v in cashless["variants"]] == [
            ("PAYPAY", "PayPay", 2500.0, 2),
            ("VISA", "VISA", 1000.0, 1),
        ]
        cash = next(p for p in payments if p["payment_code"] == "01")
        assert [(v["variant_code"], v["amount"]) for v in cash["variants"]] == [(None, 500.0)]

    def test_voids_and_returns_take_their_sign_in_the_breakdown(self):
        maker = _maker()
        summary = maker._summarize_sales_report(
            [
                _summary_row(
                    TransactionType.NormalSales.value,
                    [_pay("11", "VISA", 1000.0, 1, "VISA", "Cashless"), _pay("11", "PAYPAY", 2000.0, 1, "PayPay", "Cashless")],
                ),
                _summary_row(TransactionType.VoidSales.value, [_pay("11", "VISA", 1000.0, 1, "VISA", "Cashless")]),
            ]
        )

        cashless = maker._make_payments(summary)[0]
        assert (cashless["amount"], cashless["count"]) == (2000.0, 1)
        assert [(v["variant_code"], v["amount"], v["count"]) for v in cashless["variants"]] == [
            ("PAYPAY", 2000.0, 1),
            ("VISA", 0.0, 0),
        ]

    def test_the_line_without_a_variant_comes_last(self):
        maker = _maker()
        summary = maker._summarize_sales_report(
            [
                _summary_row(
                    TransactionType.NormalSales.value,
                    [
                        _pay("11", None, 300.0, 1, "Cashless", "Cashless"),
                        _pay("11", "VISA", 100.0, 1, "VISA", "Cashless"),
                        _pay("11", "AMEX", 200.0, 1, "AMEX", "Cashless"),
                    ],
                )
            ]
        )

        variants = maker._make_payments(summary)[0]["variants"]
        assert [v["variant_code"] for v in variants] == ["AMEX", "VISA", None]

    def test_the_newest_names_win_whatever_order_rows_arrive_in(self):
        rows = [
            _summary_row(
                TransactionType.NormalSales.value,
                [_pay("11", "VISA", 100.0, 1, "VISA old", "Cards old", when="2026-11-01T10:00:00")],
            ),
            _summary_row(
                TransactionType.ReturnSales.value,
                [_pay("11", "VISA", 50.0, 1, "VISA new", "Cards new", when="2026-11-02T10:00:00")],
            ),
        ]
        for ordered in (rows, list(reversed(rows))):
            maker = _maker()
            payment = maker._make_payments(maker._summarize_sales_report(ordered))[0]
            assert payment["payment_name"] == "Cards new"
            assert payment["variants"][0]["variant_name"] == "VISA new"

    def test_breakdown_sums_to_the_row(self):
        maker = _maker()
        summary = maker._summarize_sales_report(
            [
                _summary_row(
                    TransactionType.NormalSales.value,
                    [_pay("11", "VISA", 1000.0, 2, "VISA", "Cashless"), _pay("11", None, 700.0, 3, "Cashless", "Cashless")],
                ),
                _summary_row(TransactionType.ReturnSales.value, [_pay("11", None, 200.0, 1, "Cashless", "Cashless")]),
            ]
        )

        row = maker._make_payments(summary)[0]
        assert sum(v["amount"] for v in row["variants"]) == row["amount"]
        assert sum(v["count"] for v in row["variants"]) == row["count"]


# ---------------------------------------------------------------------------
# Totals, taxes and payments are aggregated apart, then joined (issue #384)
# ---------------------------------------------------------------------------
#
# The pipeline used to push every transaction's taxes and payments into two
# arrays and unwind one while carrying the other, so the data grew with the
# square of the number of transactions. The parity of the figures with that
# pipeline is checked against MongoDB in
# tests/integration/test_sales_report_aggregation_parity.py.

_SELECTION = dict(store_code="S001", terminal_no=1, business_date="20261201", open_counter=2)


def _pipelines(maker: SalesReportMaker, **selection):
    selection = {**_SELECTION, **selection}
    return (
        maker._create_pipeline_for_sales_report(limit=100, page=2, sort=[("store_code", 1)], **selection),
        maker._create_pipeline_for_sales_taxes(**selection),
        maker._create_pipeline_for_sales_payments(**selection),
    )


def _stage_values(pipeline: list[dict], name: str) -> list:
    return [stage[name] for stage in pipeline if name in stage]


class TestSalesPipelinesCarryNoOtherLines:
    def _maker(self) -> SalesReportMaker:
        from unittest.mock import MagicMock

        return SalesReportMaker(MagicMock(tenant_id="T001"), MagicMock(), MagicMock())

    def test_the_totals_unwind_and_collect_no_lines(self):
        totals, _, _ = _pipelines(self._maker())

        assert _stage_values(totals, "$unwind") == []
        assert "$push" not in str(totals) and "$addToSet" not in str(totals)

    def test_the_taxes_unwind_only_each_transactions_own_tax_lines(self):
        _, taxes, _ = _pipelines(self._maker())

        assert _stage_values(taxes, "$unwind") == ["$taxes"]
        assert "payments" not in str(taxes)

    def test_the_payments_unwind_only_each_transactions_own_payment_lines(self):
        _, _, payments = _pipelines(self._maker())

        assert _stage_values(payments, "$unwind") == ["$payments"]
        assert "taxes" not in str(payments)

    def test_the_three_select_the_same_transactions(self):
        for selection in ({}, {"terminal_no": None, "open_counter": None}):
            matches = [p[0]["$match"] for p in _pipelines(self._maker(), **selection)]
            assert matches[0] == matches[1] == matches[2]

        ranged = _pipelines(
            self._maker(), business_date=None, business_date_from="20261201", business_date_to="20261231"
        )
        assert all(p[0]["$match"]["business_date"] == {"$gte": "20261201", "$lte": "20261231"} for p in ranged)

    def test_only_the_totals_are_sorted_and_paged(self):
        totals, taxes, payments = _pipelines(self._maker())

        assert totals[-3:] == [{"$sort": {"store_code": 1}}, {"$skip": 100}, {"$limit": 100}]
        for pipeline in (taxes, payments):
            assert _stage_values(pipeline, "$skip") == [] and _stage_values(pipeline, "$limit") == []

    def test_rows_are_keyed_by_terminal_only_for_a_terminal_report(self):
        for terminal_no, keyed in ((1, True), (None, False)):
            for pipeline in _pipelines(self._maker(), terminal_no=terminal_no):
                row_ids = [g["_id"] for g in _stage_values(pipeline, "$group")]
                assert all(("terminal_no" in row_id) == keyed for row_id in row_ids)
                assert all("business_date" not in row_id for row_id in row_ids)


class TestJoinTaxesAndPayments:
    def test_each_row_gets_its_own_taxes_and_payments(self):
        rows = [
            {"_id": {"tenant_id": "T", "store_code": "S", "transaction_type": 101}, "total_amount": 1000},
            {"_id": {"tenant_id": "T", "store_code": "S", "transaction_type": 102}, "total_amount": 300},
        ]
        tax_rows = [
            # The same key with its fields in another order
            {"_id": {"transaction_type": 102, "store_code": "S", "tenant_id": "T"}, "taxes": [{"tax_code": "01"}]},
            {"_id": {"tenant_id": "T", "store_code": "S", "transaction_type": 101}, "taxes": [{"tax_code": "02"}]},
        ]
        payment_rows = [
            {
                "_id": {"tenant_id": "T", "store_code": "S", "transaction_type": 101},
                "payments": [{"payment_code": "01"}],
            },
        ]

        joined = SalesReportMaker._join_taxes_and_payments(rows, tax_rows, payment_rows)

        assert [r["_id"]["transaction_type"] for r in joined] == [101, 102]
        assert joined[0]["taxes"] == [{"tax_code": "02"}] and joined[1]["taxes"] == [{"tax_code": "01"}]
        assert joined[0]["payments"] == [{"payment_code": "01"}]
        assert joined[1]["payments"] == []
        assert joined[0]["total_amount"] == 1000

    def test_lines_of_a_row_not_in_the_page_are_left_out(self):
        rows = [{"_id": {"transaction_type": 101}}]
        tax_rows = [{"_id": {"transaction_type": 201}, "taxes": [{"tax_code": "01"}]}]

        joined = SalesReportMaker._join_taxes_and_payments(rows, tax_rows, [])

        assert joined == [{"_id": {"transaction_type": 101}, "taxes": [], "payments": []}]

    def test_terminal_rows_are_told_apart(self):
        rows = [
            {"_id": {"transaction_type": 101, "terminal_no": 1}},
            {"_id": {"transaction_type": 101, "terminal_no": 2}},
        ]
        payment_rows = [
            {"_id": {"transaction_type": 101, "terminal_no": 2}, "payments": [{"payment_code": "11"}]},
            {"_id": {"transaction_type": 101, "terminal_no": 1}, "payments": [{"payment_code": "01"}]},
        ]

        joined = SalesReportMaker._join_taxes_and_payments(rows, [], payment_rows)

        assert [r["payments"][0]["payment_code"] for r in joined] == ["01", "11"]


class TestGenerateReportJoinsTheThreeAggregations:
    @staticmethod
    def _maker_returning(*results):
        from unittest.mock import MagicMock

        tran = MagicMock(tenant_id="T001")
        tran.execute_pipeline = AsyncMock(side_effect=list(results))
        return SalesReportMaker(tran, MagicMock(tenant_id="T001"), MagicMock(tenant_id="T001")), tran

    @pytest.mark.asyncio
    async def test_the_report_shows_the_taxes_and_payments_of_their_rows(self):
        row_id = {"tenant_id": "T001", "store_code": "S001", "transaction_type": TransactionType.NormalSales.value}
        void_id = {**row_id, "transaction_type": TransactionType.VoidSales.value}
        rows = [
            _make_summable(
                TransactionType.NormalSales.value,
                total_amount_with_tax=3300.0,
                total_amount=3000.0,
                total_tax_amount=300.0,
                total_quantity=3,
                total_transaction_count=2,
            ),
            _make_summable(
                TransactionType.VoidSales.value,
                total_amount_with_tax=1100.0,
                total_amount=1000.0,
                total_tax_amount=100.0,
                total_quantity=1,
                total_transaction_count=1,
            ),
        ]
        rows[0]["_id"], rows[1]["_id"] = row_id, void_id
        for row in rows:
            del row["taxes"], row["payments"]
        def tax(amount, target, quantity):
            return {
                "tax_code": "01",
                "tax_name": "10%",
                "tax_amount": amount,
                "target_amount": target,
                "target_quantity": quantity,
            }

        tax_rows = [
            {"_id": void_id, "taxes": [tax(100.0, 1000.0, 1)]},
            {"_id": row_id, "taxes": [tax(300.0, 3000.0, 3)]},
        ]
        visa = _pay("11", "VISA", 1100.0, 1, "VISA", "Cards")
        payment_rows = [
            {"_id": row_id, "payments": [_pay("01", None, 2200.0, 1, "Cash", "Cash"), visa]},
            {"_id": void_id, "payments": [visa]},
        ]
        maker, tran = self._maker_returning(rows, tax_rows, payment_rows)

        report = await maker.generate_report(
            store_code="S001",
            terminal_no=None,
            business_counter=None,
            business_date=None,
            open_counter=None,
            report_scope="flash",
            report_type="sales",
            limit=100,
            page=1,
            sort=[("store_code", 1)],
            business_date_from="20261201",
            business_date_to="20261231",
        )

        assert tran.execute_pipeline.await_count == 3
        assert (report.sales_gross.amount, report.sales_gross.count) == (2200.0, 1)
        assert [(t.tax_name, t.tax_amount, t.target_amount, t.target_quantity) for t in report.taxes] == [
            ("10%", 200.0, 2000.0, 2)
        ]
        assert {p.payment_code: (p.amount, p.count) for p in report.payments} == {"01": (2200.0, 1), "11": (0.0, 0)}
        assert report.cash.logical_amount == 2200.0

    @pytest.mark.asyncio
    async def test_a_settlement_scope_reaches_all_three_and_pages_none(self):
        maker, tran = self._maker_returning([], [], [])

        await maker.generate_report(
            store_code="S001",
            terminal_no=1,
            business_counter=7,
            business_date=None,
            open_counter=None,
            report_scope="daily",
            report_type="sales",
            limit=100,
            page=1,
            sort=None,
            business_date_from="20261201",
            business_date_to="20261201",
            extra_match={"business_counter": 7},
            unbounded=True,
        )

        pipelines = [call.args[0] for call in tran.execute_pipeline.await_args_list]
        assert len(pipelines) == 3
        assert all(p[0]["$match"]["business_counter"] == 7 for p in pipelines)
        assert all(_stage_values(p, "$limit") == [] and _stage_values(p, "$skip") == [] for p in pipelines)
