"""The republish job re-sends only what the broker has not taken, and warns once (issue #230).

It used to republish every tranlog not yet ``delivered``, every 5 minutes for 24
hours. Each copy was redelivered on its own, so a tranlog a consumer could not
process was multiplied on the topic. Past 15 minutes it was also marked
``failed`` and warned about on every run, and the republish that followed set
the status back to ``published``.
"""

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from kugel_common.utils.misc import get_app_time

from app.models.documents.tranlog_delivery_status_document import TranlogDeliveryStatus
from tests.unit.test_tran_service import _make_tran_service


def _utc_naive(minutes_ago: float) -> datetime:
    """A time as MongoDB returns it: naive UTC."""
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).replace(tzinfo=None)


def _status(status: str, minutes_old: int, warning_sent_at=None, **fields) -> TranlogDeliveryStatus:
    created = _utc_naive(minutes_old)
    return TranlogDeliveryStatus(
        event_id=f"evt-{status}-{minutes_old}",
        published_at=created,
        created_at=created,
        status=status,
        tenant_id="T1",
        store_code="S1",
        terminal_no=1,
        transaction_no=1,
        business_date="20261022",
        open_counter=1,
        payload={"event_id": f"evt-{status}-{minutes_old}"},
        services=[TranlogDeliveryStatus.ServiceStatus(service_name="journal", status="pending")],
        last_updated_at=created,
        warning_sent_at=warning_sent_at,
        **fields,
    )


async def _run(*statuses, read_up_to=None, claimed=True, claim_warning=True, claim_publish=True):
    svc = _make_tran_service()
    repo = svc.tranlog_delivery_status_repo
    repo.find_pending_deliveries = AsyncMock(return_value=list(statuses))
    repo.update_delivery_status = AsyncMock(return_value=True)
    repo.claim_warning = AsyncMock(return_value=claim_warning)
    repo.mark_handed_off = AsyncMock(return_value=True)
    repo.find_latest_received_published_at = AsyncMock(return_value=read_up_to)
    repo.claim_republish = AsyncMock(return_value=claimed)
    repo.mark_republished = AsyncMock(return_value=True)
    repo.claim_publish = AsyncMock(return_value=claim_publish)
    with patch("app.services.tran_service.send_warning_notification", new_callable=AsyncMock) as warn:
        await svc.republish_undelivered_tranlog_async()
    return svc, repo, warn


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "publish_failed"])
@pytest.mark.parametrize("minutes_old", [10, 180])
async def test_a_tranlog_the_broker_has_not_taken_is_republished(status, minutes_old):
    svc, _, _ = await _run(_status(status, minutes_old))

    svc.pubsub_manager.publish_message_async.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["published", "partially_delivered", "failed"])
@pytest.mark.parametrize("minutes_old", [10, 180])
async def test_a_tranlog_the_broker_has_taken_is_not_republished(status, minutes_old):
    svc, _, _ = await _run(_status(status, minutes_old, handed_off_at=_utc_naive(minutes_old)))

    svc.pubsub_manager.publish_message_async.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("minutes_old", [10, 180])
async def test_a_failed_tranlog_written_before_the_status_split_is_republished(minutes_old):
    # The old job overwrote every undelivered tranlog with "failed", and a republish
    # the broker refused left it there, without the hand-off ever being recorded.
    svc, _, _ = await _run(_status("failed", minutes_old))

    svc.pubsub_manager.publish_message_async.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "published"])
async def test_an_old_undelivered_tranlog_is_warned_about_once(status):
    _, repo, warn = await _run(_status(status, 180))

    warn.assert_awaited_once()
    repo.claim_warning.assert_awaited_once_with(event_id=f"evt-{status}-180")


@pytest.mark.asyncio
async def test_a_warning_for_a_tranlog_a_consumer_failed_on_points_to_its_dead_letters():
    status = _status("partially_delivered", 180, handed_off_at=_utc_naive(180))
    status.services = [
        TranlogDeliveryStatus.ServiceStatus(service_name="report", status="failed"),
        TranlogDeliveryStatus.ServiceStatus(service_name="journal", status="received"),
        TranlogDeliveryStatus.ServiceStatus(service_name="stock", status="failed"),
    ]

    _, _, warn = await _run(status)

    message = warn.await_args.kwargs["message"]
    assert "Reported failed by report, stock" in message
    assert "GET /api/v1/tenants/T1/dead-letters" in message
    assert "journal" not in message.split("Reported failed by", 1)[1]


@pytest.mark.asyncio
async def test_a_warning_with_no_consumer_failure_does_not_mention_dead_letters():
    _, _, warn = await _run(_status("published", 180))

    assert "dead letters" not in warn.await_args.kwargs["message"]


@pytest.mark.asyncio
async def test_a_tranlog_already_warned_about_is_not_warned_about_again():
    _, repo, warn = await _run(_status("published", 180, warning_sent_at=datetime.now()))

    warn.assert_not_awaited()
    repo.claim_warning.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_worker_that_does_not_hold_the_warning_does_not_send_it():
    # Another worker claimed it first: the job runs in every uvicorn worker.
    _, _, warn = await _run(_status("published", 180), claim_warning=False)

    warn.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failure_to_claim_the_warning_skips_the_warning_not_the_republish():
    svc = _make_tran_service()
    repo = svc.tranlog_delivery_status_repo
    repo.find_pending_deliveries = AsyncMock(return_value=[_status("publish_failed", 180)])
    repo.update_delivery_status = AsyncMock(return_value=True)
    repo.claim_publish = AsyncMock(return_value=True)
    repo.mark_handed_off = AsyncMock(return_value=True)
    repo.claim_warning = AsyncMock(side_effect=RuntimeError("db down"))
    with patch("app.services.tran_service.send_warning_notification", new_callable=AsyncMock) as warn:
        await svc.republish_undelivered_tranlog_async()

    warn.assert_not_awaited()
    svc.pubsub_manager.publish_message_async.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_tranlog_not_handed_off_is_still_republished_after_its_warning():
    svc, _, warn = await _run(_status("publish_failed", 180, warning_sent_at=datetime.now()))

    warn.assert_not_awaited()
    svc.pubsub_manager.publish_message_async.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_status_of_an_old_tranlog_is_not_overwritten_with_failed():
    _, repo, _ = await _run(_status("published", 180))

    assert not any(call.kwargs.get("status") == "failed" for call in repo.update_delivery_status.await_args_list)


@pytest.mark.asyncio
async def test_a_publish_the_broker_takes_records_the_hand_off():
    svc = _make_tran_service()
    svc.tranlog_delivery_status_repo.mark_handed_off = AsyncMock(return_value=True)

    await svc._publish_tranlog_async({"event_id": "evt-1"})

    svc.tranlog_delivery_status_repo.mark_handed_off.assert_awaited_once_with(event_id="evt-1")


@pytest.mark.asyncio
async def test_a_publish_the_broker_refuses_is_recorded_as_publish_failed():
    svc = _make_tran_service()
    svc.pubsub_manager.publish_message_async = AsyncMock(return_value=(False, "broker down"))
    svc.tranlog_delivery_status_repo.update_delivery_status = AsyncMock(return_value=True)

    await svc._publish_tranlog_async({"event_id": "evt-1"})

    svc.tranlog_delivery_status_repo.update_delivery_status.assert_awaited_once_with(
        event_id="evt-1", status="publish_failed"
    )


# ---------------------------------------------------------------------------
# A tranlog a consumer has read past is sent once more
# ---------------------------------------------------------------------------
# The broker took it, but a consumer has since acknowledged a tranlog handed off
# later and still not this one. It is most likely not in the queue: published
# before the subscriber's queue existed, or processed with the acknowledgement lost.

READ_PAST = datetime.now(timezone.utc) - timedelta(minutes=10)


def _taken(status="published", **fields):
    # Handed off 30 minutes ago, past the 15-minute wait.
    return _status(status, 30, handed_off_at=_utc_naive(30), **fields)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["published", "partially_delivered"])
async def test_a_tranlog_a_consumer_read_past_is_sent_once_more(status):
    svc, repo, _ = await _run(_taken(status), read_up_to=READ_PAST)

    svc.pubsub_manager.publish_message_async.assert_awaited_once()
    repo.mark_republished.assert_awaited_once_with(event_id=f"evt-{status}-30")
    # The status is left alone, so the every-run republish does not send it too.
    repo.update_delivery_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_consumer_that_acknowledged_nothing_later_is_left_to_the_queue():
    svc, repo, _ = await _run(_taken(), read_up_to=None)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()
    repo.claim_republish.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_consumer_that_has_not_read_this_far_is_left_to_the_queue():
    svc, _, _ = await _run(_taken(), read_up_to=datetime.now(timezone.utc) - timedelta(minutes=60))

    svc.pubsub_manager.publish_message_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_consumer_that_reported_failure_is_left_to_the_dead_letter_queue():
    status = _taken()
    status.services = [TranlogDeliveryStatus.ServiceStatus(service_name="journal", status="failed")]

    svc, _, _ = await _run(status, read_up_to=READ_PAST)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_tranlog_already_sent_once_more_is_not_sent_again():
    svc, _, _ = await _run(_taken(republished_at=_utc_naive(5)), read_up_to=READ_PAST)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_tranlog_all_consumers_failed_on_is_not_sent_once_more():
    svc, _, _ = await _run(_taken("failed"), read_up_to=READ_PAST)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_tranlog_handed_off_within_the_wait_is_not_sent_once_more():
    # Created long ago, but the broker took it only 5 minutes ago (a refused publish).
    status = _status("published", 120, handed_off_at=_utc_naive(5))

    svc, _, _ = await _run(status, read_up_to=READ_PAST)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()


@pytest.mark.asyncio
async def test_only_the_worker_holding_the_claim_sends_it():
    svc, repo, _ = await _run(_taken(), read_up_to=READ_PAST, claimed=False)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()
    repo.mark_republished.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_send_the_broker_refuses_is_left_for_the_next_run():
    svc = _make_tran_service()
    svc.pubsub_manager.publish_message_async = AsyncMock(return_value=(False, "down"))
    repo = svc.tranlog_delivery_status_repo
    repo.find_pending_deliveries = AsyncMock(return_value=[_taken()])
    repo.find_latest_received_published_at = AsyncMock(return_value=READ_PAST)
    repo.claim_republish = AsyncMock(return_value=True)
    repo.mark_republished = AsyncMock()
    repo.update_delivery_status = AsyncMock()
    repo.claim_warning = AsyncMock(return_value=False)
    with patch("app.services.tran_service.send_warning_notification", new_callable=AsyncMock):
        await svc.republish_undelivered_tranlog_async()

    repo.mark_republished.assert_not_awaited()
    # Not publish_failed: the every-run republish would then send it as well.
    repo.update_delivery_status.assert_not_awaited()


@pytest.mark.asyncio
async def test_each_consumer_position_is_looked_up_once_per_run():
    first, second = _taken(), _taken("partially_delivered")

    _, repo, _ = await _run(first, second, read_up_to=READ_PAST)

    repo.find_latest_received_published_at.assert_awaited_once()


@pytest.fixture(params=["Asia/Tokyo", "America/New_York"])
def process_tz_not_utc(request, monkeypatch):
    """The process clock is not UTC, as on a store PC or an image that sets TZ (issue #236)."""
    monkeypatch.setenv("TZ", request.param)
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.asyncio
async def test_a_tranlog_just_written_is_left_alone_whatever_the_process_tz(process_tz_not_utc):
    # East of UTC, the local clock read every tranlog as hours old: republished at once.
    svc, _, warn = await _run(_status("pending", 1))

    svc.pubsub_manager.publish_message_async.assert_not_awaited()
    warn.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_tranlog_past_the_interval_is_republished_not_warned_about_whatever_the_process_tz(process_tz_not_utc):
    # East of UTC every tranlog was past the failed period and warned about on its first
    # check; west of UTC it was held back for hours.
    svc, _, warn = await _run(_status("pending", 10))

    svc.pubsub_manager.publish_message_async.assert_awaited_once()
    warn.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "publish_failed"])
async def test_only_the_process_holding_the_publish_claim_sends_it(status):
    """Issue #297: the job runs in every process, and each used to send every tranlog."""
    svc, repo, _ = await _run(_status(status, 10), claim_publish=False)

    svc.pubsub_manager.publish_message_async.assert_not_awaited()
    repo.claim_publish.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_publish_claim_ends_before_the_next_run():
    before = get_app_time()
    _, repo, _ = await _run(_status("pending", 10))

    lasts = repo.claim_publish.await_args.kwargs["until"] - before
    assert timedelta(minutes=4) < lasts < timedelta(minutes=5)


@pytest.mark.asyncio
async def test_a_claim_taken_late_in_a_long_run_still_lasts():
    # Counted from the start of the run, the second claim would have expired before
    # it was taken, and another process would send the same tranlog (issue #297).
    svc = _make_tran_service()
    repo = svc.tranlog_delivery_status_repo
    repo.find_pending_deliveries = AsyncMock(return_value=[_status("pending", 10), _status("publish_failed", 11)])
    repo.mark_handed_off = AsyncMock(return_value=True)
    clock = [get_app_time()]
    claims = []

    async def claim(event_id, until):
        claims.append(until - clock[0])
        return True

    async def slow_publish(*args, **kwargs):
        clock[0] += timedelta(minutes=6)
        return True, None

    repo.claim_publish = AsyncMock(side_effect=claim)
    svc.pubsub_manager.publish_message_async = AsyncMock(side_effect=slow_publish)
    with patch("app.services.tran_service.get_app_time", side_effect=lambda: clock[0]):
        await svc.republish_undelivered_tranlog_async()

    assert claims == [timedelta(minutes=4.5)] * 2
