# Copyright 2026 masa@kugel
"""business_counter narrows every report to its session (#354)."""

import os

import pytest
import pytest_asyncio
from kugel_common.database import database as db_helper
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument

from app.database import database_setup
from app.models.documents.cash_in_out_log import CashInOutLog
from app.models.documents.open_close_log import OpenCloseLog
from app.models.repositories.cash_in_out_log_repository import CashInOutLogRepository
from app.models.repositories.category_master_web_repository import CategoryMasterWebRepository
from app.models.repositories.open_close_log_repository import OpenCloseLogRepository
from app.models.repositories.tranlog_repository import TranlogRepository
from app.services.plugins.payment_report_maker import PaymentReportMaker

from . import test_daily_from_settlement as daily

TENANT = daily.TENANT
STORE = daily.STORE
DATE = daily.DATE
REPORT_TYPES = ("sales", "category", "item", "payment", "promotion")

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _no_master_data(monkeypatch):
    """Names come from master-data over HTTP; this tier has none to ask."""

    async def no_categories(self):
        return {}

    async def no_payments(self, tenant_id, store_code):
        return {}, {}

    monkeypatch.setattr(CategoryMasterWebRepository, "get_categories", no_categories)
    monkeypatch.setattr(PaymentReportMaker, "_fetch_payment_master", no_payments)


@pytest_asyncio.fixture
async def db():
    database = await db_helper.get_db_async(f"{os.environ.get('DB_NAME_PREFIX')}_{TENANT}")
    await database.client.drop_database(database.name)
    await database_setup.execute(TENANT)
    yield database
    await database.client.drop_database(database.name)


async def _session(db, business_counter, amount, *, settle):
    """One session with a sale, a cash-in and (when settled) a close.

    Every session has open counter 1, as after a terminal is registered again.
    """
    await daily._open(db, 1, business_counter)
    await TranlogRepository(db, TENANT).create_tranlog_async(daily._sale(1, business_counter, 1, amount=amount))
    await CashInOutLogRepository(db, TENANT).create_cash_in_out_log(
        CashInOutLog(
            tenant_id=TENANT,
            store_code=STORE,
            terminal_no=1,
            business_date=DATE,
            open_counter=1,
            business_counter=business_counter,
            amount=float(amount),
            description="float",
            generate_date_time=f"{DATE}T09:0{business_counter % 10}:00",
        )
    )
    if settle:
        await daily._settle(db, 1, business_counter)


async def _flash(db, report_type="sales", **kwargs):
    return await daily._service(db).get_report_for_terminal_async(
        store_code=STORE,
        terminal_no=1,
        report_scope="flash",
        report_type=report_type,
        business_date=DATE,
        limit=100,
        page=1,
        **kwargs,
    )


def _figures(report):
    """The report without what names it: when it was made and what was asked for."""
    dumped = report.model_dump()
    return {
        k: v
        for k, v in dumped.items()
        if k not in ("generate_date_time", "open_counter", "business_counter", "receipt_text", "journal_text")
    }


@pytest.mark.parametrize("report_type", REPORT_TYPES)
async def test_flash_is_narrowed_to_the_session(db, report_type):
    await _session(db, 13, 1000, settle=False)
    alone = _figures(await _flash(db, report_type))
    await _session(db, 14, 5000, settle=False)

    assert _figures(await _flash(db, report_type, business_counter=13)) == alone
    if report_type != "promotion":  # no sale here carries a promotion
        assert _figures(await _flash(db, report_type)) != alone


async def test_flash_for_the_store_is_narrowed_too(db):
    await _session(db, 13, 1000, settle=False)
    await _session(db, 14, 5000, settle=False)

    report = await daily._service(db).get_report_for_store_async(
        store_code=STORE,
        report_scope="flash",
        report_type="sales",
        business_date=DATE,
        business_counter=14,
        limit=100,
        page=1,
    )

    assert report.sales_gross.amount == 5500


async def test_flash_cash_is_the_sessions_own(db):
    await _session(db, 13, 1000, settle=False)
    await _session(db, 14, 5000, settle=False)
    for business_counter, physical in ((13, 2100.0), (14, 9999.0)):
        await OpenCloseLogRepository(db, TENANT).create_open_close_log(
            OpenCloseLog(
                tenant_id=TENANT,
                store_code=STORE,
                terminal_no=1,
                business_date=DATE,
                open_counter=1,
                business_counter=business_counter,
                operation="close",
                terminal_info=TerminalInfoDocument(
                    tenant_id=TENANT, store_code=STORE, terminal_no=1, physical_amount=physical
                ),
                generate_date_time=f"{DATE}T21:0{business_counter % 10}:00",
            )
        )

    cash = (await _flash(db, business_counter=13)).cash

    assert cash.cash_in.amount == 1000
    assert cash.logical_amount == 2100
    assert cash.physical_amount == 2100


@pytest.mark.parametrize("report_type", REPORT_TYPES)
async def test_daily_for_an_unknown_session_is_empty(db, report_type):
    """It used to answer the whole day's live figures, an unsettled session included."""
    empty = _figures(await daily._terminal_daily(db, 1, report_type))
    await _session(db, 13, 1000, settle=True)
    await _session(db, 14, 5000, settle=False)

    report = await daily._terminal_daily(db, 1, report_type, business_counter=99)

    assert _figures(report) == empty


async def test_daily_without_a_settled_session_never_counts_live_logs(db):
    # A log without a business counter belongs to no session, so nothing refuses
    # the request; it is still not a settled figure.
    sale = daily._sale(1, 13, 1)
    sale.business_counter = None
    await TranlogRepository(db, TENANT).create_tranlog_async(sale)

    assert (await daily._terminal_daily(db, 1)).sales_gross.amount == 0
