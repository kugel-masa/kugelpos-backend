"""The undelivered-terminallog warning sends only the fields that identify the log (issue #390).

It used to send the whole delivery status document, so the terminal log itself
(``payload``) and the failure text each consumer reported (``services[].message``)
left the system through Slack.
"""

import json
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.models.documents.terminallog_delivery_status_document import TerminallogDeliveryStatus
from tests.unit.test_terminal_service_logging import make_service

PAYLOAD_SECRET = "payload-staff-pin-938271"
MESSAGE_SECRET = "consumer-message-staff-secret"

ALLOWED_CONTEXT_FIELDS = {
    "event_id",
    "tenant_id",
    "store_code",
    "terminal_no",
    "open_counter",
    "business_date",
    "published_at",
    "handed_off_at",
    "status",
    "services",
}
# Added by the notifier itself to every message.
NOTIFIER_FIELDS = {"Time", "Level", "Service"}


class _FakeResponse:
    status = 200

    async def text(self) -> str:
        return "ok"

    async def __aenter__(self) -> "_FakeResponse":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None


class _RecordingSession:
    """Stands in for aiohttp.ClientSession and keeps each body posted to Slack."""

    bodies: list[str] = []

    async def __aenter__(self) -> "_RecordingSession":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    def post(self, url: str, data: str, headers: dict[str, str]) -> _FakeResponse:
        _RecordingSession.bodies.append(data)
        return _FakeResponse()


def _old_status() -> TerminallogDeliveryStatus:
    created = (datetime.now(timezone.utc) - timedelta(minutes=180)).replace(tzinfo=None)
    return TerminallogDeliveryStatus(
        event_id="evt-390",
        published_at=created,
        created_at=created,
        status="partially_delivered",
        tenant_id="T1",
        store_code="S1",
        terminal_no=1,
        business_date="20261022",
        open_counter=3,
        payload={"event_id": "evt-390", "event_type": "cash_in_out", "staff": {"pin": PAYLOAD_SECRET}},
        services=[
            TerminallogDeliveryStatus.ServiceStatus(service_name="report", status="failed", message=MESSAGE_SECRET),
            TerminallogDeliveryStatus.ServiceStatus(service_name="journal", status="received"),
        ],
        last_updated_at=created,
        handed_off_at=created,
    )


@pytest.mark.asyncio
async def test_the_undelivered_warning_sends_only_the_listed_fields():
    svc, repos = make_service()
    svc.pubsub_manager = AsyncMock()
    svc.pubsub_manager.publish_message_async.return_value = (True, None)
    repo = repos["terminal_log_delivery_status_repo"]
    repo.find_pending_deliveries.return_value = [_old_status()]
    repo.find_latest_received_published_at.return_value = None
    repo.claim_republish.return_value = False
    repo.claim_warning.return_value = True
    _RecordingSession.bodies = []

    with (
        patch("kugel_common.utils.slack_notifier.SLACK_WEBHOOK_URL", "https://hooks.example.invalid/x"),
        patch("kugel_common.utils.slack_notifier.aiohttp.ClientSession", _RecordingSession),
    ):
        await svc.republish_undelivered_terminallog_async()

    assert len(_RecordingSession.bodies) == 1
    body = _RecordingSession.bodies[0]
    fields = json.loads(body)["attachments"][0]["fields"]
    titles = [field["title"] for field in fields]
    assert len(titles) == len(set(titles))
    assert set(titles) == ALLOWED_CONTEXT_FIELDS | NOTIFIER_FIELDS
    assert PAYLOAD_SECRET not in body
    assert MESSAGE_SECRET not in body

    values = {field["title"]: field["value"] for field in fields}
    assert values["event_id"] == "evt-390"
    assert values["open_counter"] == "3"
    assert "report" in values["services"] and "failed" in values["services"]
    assert "journal" in values["services"] and "received" in values["services"]
