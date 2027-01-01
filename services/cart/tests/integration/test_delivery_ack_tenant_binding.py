"""A delivery acknowledgement updates only its own tenant's log, against real MongoDB (issue #391).

The delivery-status collection is shared by all tenants. An acknowledgement used to
match on event_id alone, so a consumer authenticated for tenant A could move a log
of tenant B by its event_id.
"""

import os
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from pymongo import AsyncMongoClient

from app.config.settings import settings
from app.exceptions import InternalErrorException
from app.models.repositories.tranlog_delivery_status_repository import TranlogDeliveryStatusRepository
from app.services.tran_service import TranService

TENANT_A = "TEST_TENANT_391A"
TENANT_B = "TEST_TENANT_391B"
CONSUMERS = ("report", "journal", "stock")


@pytest_asyncio.fixture
async def db():
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017/?replicaSet=rs0&directConnection=true")
    client = AsyncMongoClient(uri)
    database = client[f"{settings.DB_NAME_PREFIX}_TEST_COMMONS_391_{uuid.uuid4().hex[:8]}"]
    yield database
    await client.drop_database(database.name)
    await client.close()


def _terminal_info(tenant_id: str):
    info = MagicMock()
    info.tenant_id = tenant_id
    info.store_code = "S391"
    info.terminal_no = 1
    info.business_date = "20261231"
    info.open_counter = 1
    info.business_counter = 1
    return info


async def _service(db, tenant_id: str) -> tuple[TranService, TranlogDeliveryStatusRepository]:
    repo = TranlogDeliveryStatusRepository(db=db, terminal_info=_terminal_info(tenant_id))
    await repo.initialize()
    with (
        patch("app.services.tran_service.CartStrategyManager") as strategies,
        patch("app.services.tran_service.PubsubManager") as pubsub,
    ):
        receipt = MagicMock()
        receipt.name = "default"
        strategies.return_value.load_strategies.return_value = [receipt]
        pubsub.return_value.publish_message_async = AsyncMock(return_value=(True, None))
        svc = TranService(
            terminal_info=_terminal_info(tenant_id),
            terminal_counter_repo=MagicMock(),
            tranlog_repo=MagicMock(),
            tranlog_delivery_status_repo=repo,
            settings_master_repo=MagicMock(),
            payment_master_repo=MagicMock(),
            transaction_status_repo=MagicMock(),
        )
    return svc, repo


async def _stored_log(repo: TranlogDeliveryStatusRepository) -> str:
    event_id = str(uuid.uuid4())
    await repo.create_status_async(
        event_id=event_id,
        transaction_no=1,
        payload={"event_id": event_id},
        services=[{"service_name": name, "status": "pending"} for name in CONSUMERS],
    )
    await repo.mark_handed_off(event_id)
    return event_id


async def _raw(db, event_id: str) -> dict:
    return await db[settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS].find_one({"event_id": event_id})


@pytest.mark.asyncio
async def test_tenant_a_cannot_acknowledge_a_log_of_tenant_b_by_its_event_id(db):
    svc_a, _ = await _service(db, TENANT_A)
    _, repo_b = await _service(db, TENANT_B)
    event_b = await _stored_log(repo_b)
    before = await _raw(db, event_b)

    for consumer in CONSUMERS:
        with pytest.raises(InternalErrorException):
            await svc_a.update_delivery_status_async(
                event_id=event_b, status="received", service_name=consumer, message=None
            )

    assert await _raw(db, event_b) == before


@pytest.mark.asyncio
async def test_each_consumer_acknowledges_its_own_tenant_log_and_it_becomes_delivered(db):
    svc_a, repo_a = await _service(db, TENANT_A)
    _, repo_b = await _service(db, TENANT_B)
    event_a = await _stored_log(repo_a)
    event_b = await _stored_log(repo_b)
    before_b = await _raw(db, event_b)

    for consumer in CONSUMERS:
        await svc_a.update_delivery_status_async(
            event_id=event_a, status="received", service_name=consumer, message=None
        )

    stored = await repo_a.find_by_event_id(event_a, tenant_id=TENANT_A)
    assert [s.status for s in stored.services] == ["received"] * len(CONSUMERS)
    assert stored.status == "delivered"
    assert await _raw(db, event_b) == before_b
