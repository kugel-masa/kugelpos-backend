"""The republish job against real MongoDB (issue #230).

A tranlog the broker has taken is not republished, however long it stays
undelivered; one the broker refused keeps being republished. Each raises one
warning, and its status is not overwritten.
"""

import os
import uuid
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from pymongo import AsyncMongoClient

from kugel_common.utils.misc import get_app_time

from app.config.settings import settings
from app.models.repositories.tranlog_delivery_status_repository import TranlogDeliveryStatusRepository
from app.services.tran_service import TranService

TENANT = "TEST_TENANT_230"


@pytest_asyncio.fixture
async def db():
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017/?replicaSet=rs0&directConnection=true")
    client = AsyncMongoClient(uri)
    database = client[f"{settings.DB_NAME_PREFIX}_{TENANT}"]
    yield database
    await client.drop_database(database.name)
    await client.close()


def _terminal_info():
    info = MagicMock()
    info.tenant_id = TENANT
    info.store_code = "S230"
    info.terminal_no = 1
    info.business_date = "20261022"
    info.open_counter = 1
    info.business_counter = 1
    return info


async def _service(db, publish_ok: bool):
    repo = TranlogDeliveryStatusRepository(db=db, terminal_info=_terminal_info())
    await repo.initialize()
    with (
        patch("app.services.tran_service.CartStrategyManager") as strategies,
        patch("app.services.tran_service.PubsubManager") as pubsub,
    ):
        receipt = MagicMock()
        receipt.name = "default"
        strategies.return_value.load_strategies.return_value = [receipt]
        pubsub.return_value.publish_message_async = AsyncMock(return_value=(publish_ok, None if publish_ok else "down"))
        svc = TranService(
            terminal_info=_terminal_info(),
            terminal_counter_repo=MagicMock(),
            tranlog_repo=MagicMock(),
            tranlog_delivery_status_repo=repo,
            settings_master_repo=MagicMock(),
            payment_master_repo=MagicMock(),
            transaction_status_repo=MagicMock(),
        )
    return svc, repo


async def _finalize_and_age(db, svc, repo) -> str:
    """Create the delivery status as finalize does, publish it, and age it past the warning threshold."""
    event_id = str(uuid.uuid4())
    await repo.create_status_async(
        event_id=event_id,
        transaction_no=1,
        payload={"event_id": event_id},
        services=[{"service_name": "journal", "status": "pending"}],
    )
    stored = await repo.find_by_event_id(event_id)
    assert stored.status == "pending"

    await svc._publish_tranlog_async({"event_id": event_id})

    old = get_app_time() - timedelta(hours=3)
    await db[settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS].update_one(
        {"event_id": event_id}, {"$set": {"created_at": old, "published_at": old}}
    )
    return event_id


async def _expire_publish_claims(db):
    """As if the next run had come: the claim ends a little before it (issue #297)."""
    await db[settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS].update_many(
        {"publish_claim_expires_at": {"$ne": None}},
        {"$set": {"publish_claim_expires_at": get_app_time() - timedelta(seconds=1)}},
    )


async def _republish_twice(db, svc):
    with patch("app.services.tran_service.send_warning_notification", new_callable=AsyncMock) as warn:
        svc.pubsub_manager.publish_message_async.reset_mock()
        await svc.republish_undelivered_tranlog_async()
        await _expire_publish_claims(db)
        await svc.republish_undelivered_tranlog_async()
    return warn


@pytest.mark.asyncio
async def test_a_tranlog_the_broker_took_is_warned_about_once_and_not_republished(db):
    svc, repo = await _service(db, publish_ok=True)
    event_id = await _finalize_and_age(db, svc, repo)

    warn = await _republish_twice(db, svc)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()
    assert warn.await_count == 1
    stored = await repo.find_by_event_id(event_id)
    assert stored.status == "published"
    assert stored.warning_sent_at is not None


@pytest.mark.asyncio
async def test_a_tranlog_the_broker_refused_keeps_being_republished_and_is_warned_about_once(db):
    svc, repo = await _service(db, publish_ok=False)
    event_id = await _finalize_and_age(db, svc, repo)
    assert (await repo.find_by_event_id(event_id)).status == "publish_failed"

    warn = await _republish_twice(db, svc)

    assert svc.pubsub_manager.publish_message_async.await_count == 2
    assert warn.await_count == 1
    assert (await repo.find_by_event_id(event_id)).status == "publish_failed"


@pytest.mark.asyncio
async def test_a_failed_tranlog_written_before_the_status_split_is_republished_once(db):
    # As the old job left it: overwritten with "failed", the republish refused, and
    # none of the fields this change added.
    svc, repo = await _service(db, publish_ok=True)
    event_id = await _finalize_and_age(db, svc, repo)
    await db[settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS].update_one(
        {"event_id": event_id},
        {"$set": {"status": "failed"}, "$unset": {"handed_off_at": "", "warning_sent_at": "", "republished_at": ""}},
    )

    await _republish_twice(db, svc)

    assert svc.pubsub_manager.publish_message_async.await_count == 1
    stored = await repo.find_by_event_id(event_id)
    assert stored.status == "published"
    assert stored.handed_off_at is not None


async def _age(db, event_id, minutes, **fields):
    at = get_app_time() - timedelta(minutes=minutes)
    await db[settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS].update_one(
        {"event_id": event_id},
        {"$set": {"created_at": at, "published_at": at, "handed_off_at": at, "warning_sent_at": at, **fields}},
    )


async def _skipped_and_later(db, svc, repo):
    """Two tranlogs the broker took; journal acknowledged the later one, not the earlier."""
    skipped = await _finalize_and_age(db, svc, repo)
    later = await _finalize_and_age(db, svc, repo)
    await _age(db, skipped, 40)
    await _age(db, later, 30)
    await svc.update_delivery_status_async(event_id=later, status="received", service_name="journal", message="")
    # Acknowledged 20 minutes ago, past the one-run margin.
    await db[settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS].update_one(
        {"event_id": later},
        {"$set": {"services.$[e].update_time": get_app_time() - timedelta(minutes=20)}},
        array_filters=[{"e.service_name": "journal"}],
    )
    return skipped, later


@pytest.mark.asyncio
async def test_a_tranlog_the_consumer_read_past_is_sent_once_more_and_only_once(db):
    svc, repo = await _service(db, publish_ok=True)
    skipped, later = await _skipped_and_later(db, svc, repo)

    await _republish_twice(db, svc)

    sent = [call.kwargs["message"]["event_id"] for call in svc.pubsub_manager.publish_message_async.await_args_list]
    assert sent == [skipped]
    stored = await repo.find_by_event_id(skipped)
    assert stored.republished_at is not None
    assert stored.status == "published"
    assert (await repo.find_by_event_id(later)).status == "delivered"


@pytest.mark.asyncio
async def test_two_workers_send_a_skipped_tranlog_once_between_them(db):
    import asyncio

    first, repo = await _service(db, publish_ok=True)
    second, _ = await _service(db, publish_ok=True)
    skipped, _ = await _skipped_and_later(db, first, repo)
    first.pubsub_manager.publish_message_async.reset_mock()

    with patch("app.services.tran_service.send_warning_notification", new_callable=AsyncMock):
        await asyncio.gather(first.republish_undelivered_tranlog_async(), second.republish_undelivered_tranlog_async())

    sends = (
        first.pubsub_manager.publish_message_async.await_count + second.pubsub_manager.publish_message_async.await_count
    )
    assert sends == 1


@pytest.mark.asyncio
async def test_a_tranlog_no_consumer_read_past_is_left_to_the_queue(db):
    svc, repo = await _service(db, publish_ok=True)
    event_id = await _finalize_and_age(db, svc, repo)
    await _age(db, event_id, 40)

    await _republish_twice(db, svc)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()
    assert (await repo.find_by_event_id(event_id)).republished_at is None


@pytest.mark.asyncio
async def test_two_workers_warn_about_an_undelivered_tranlog_once_between_them(db):
    import asyncio

    first, repo = await _service(db, publish_ok=True)
    second, _ = await _service(db, publish_ok=True)
    await _finalize_and_age(db, first, repo)

    with patch("app.services.tran_service.send_warning_notification", new_callable=AsyncMock) as warn:
        await asyncio.gather(first.republish_undelivered_tranlog_async(), second.republish_undelivered_tranlog_async())

    assert warn.await_count == 1


# --- Issue #297: one send per run, however many processes run the job ---------


@pytest.mark.asyncio
async def test_a_tranlog_the_broker_refused_is_sent_once_per_run_by_all_processes_together(db):
    import asyncio

    workers = [(await _service(db, publish_ok=False))[0] for _ in range(4)]
    _, repo = await _service(db, publish_ok=False)
    event_id = await _finalize_and_age(db, workers[0], repo)

    def sends():
        return sum(w.pubsub_manager.publish_message_async.await_count for w in workers)

    for w in workers:
        w.pubsub_manager.publish_message_async.reset_mock()
    with patch("app.services.tran_service.send_warning_notification", new_callable=AsyncMock):
        await asyncio.gather(*(w.republish_undelivered_tranlog_async() for w in workers))
        assert sends() == 1
        # A process whose run comes a little later, within the same interval
        await workers[1].republish_undelivered_tranlog_async()
        assert sends() == 1
        await _expire_publish_claims(db)
        await asyncio.gather(*(w.republish_undelivered_tranlog_async() for w in workers))
    assert sends() == 2
    assert (await repo.find_by_event_id(event_id)).status == "publish_failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("state", [{"status": "pending"}, {"status": "publish_failed"}, {"status": "failed"}])
async def test_one_of_many_concurrent_claims_wins_and_an_expired_one_is_taken_over(db, state):
    import asyncio

    svc, repo = await _service(db, publish_ok=False)
    event_id = await _finalize_and_age(db, svc, repo)
    await db[settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS].update_one({"event_id": event_id}, {"$set": state})

    for _ in range(10):  # each round starts from an expired claim
        until = get_app_time() + timedelta(minutes=4)
        claims = await asyncio.gather(*(repo.claim_publish(event_id=event_id, until=until) for _ in range(8)))
        assert claims.count(True) == 1
        await _expire_publish_claims(db)


@pytest.mark.asyncio
async def test_a_tranlog_handed_off_since_it_was_read_cannot_be_claimed(db):
    svc, repo = await _service(db, publish_ok=True)
    event_id = await _finalize_and_age(db, svc, repo)
    until = get_app_time() + timedelta(minutes=4)

    assert await repo.claim_publish(event_id=event_id, until=until) is False
    # Every consumer reported failure: "failed", but the broker did take it.
    await db[settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS].update_one({"event_id": event_id}, {"$set": {"status": "failed"}})
    assert await repo.claim_publish(event_id=event_id, until=until) is False
