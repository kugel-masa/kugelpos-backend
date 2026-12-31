"""The acknowledgement to cart is sent only with a service token (issue #391).

Cart refuses PUBSUB_NOTIFY_API_KEY on its delivery-status endpoint: it names
neither a tenant nor a service. When no service token can be created, nothing is
sent to cart, and the failure is logged.
"""

import logging
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest

from kugel_common.config.settings import settings as common_settings

from app.api.v1 import stock as stock_api
from app.exceptions.stock_exceptions import ExternalServiceError

TRANLOG = {
    "event_id": "evt-391",
    "tenant_id": "test-tenant",
    "store_code": "STORE01",
    "terminal_no": 1,
    "transaction_no": 100,
}


def _fake_client():
    client = MagicMock()
    client.post = AsyncMock()

    @asynccontextmanager
    async def get_service_client(service_name):
        yield client

    return client, get_service_client


@pytest.mark.asyncio
async def test_nothing_is_sent_to_cart_without_a_service_token(caplog):
    client, get_service_client = _fake_client()
    with (
        patch.object(stock_api, "create_service_token", side_effect=RuntimeError("no signing key")),
        patch.object(stock_api, "get_service_client", get_service_client),
        caplog.at_level(logging.ERROR),
    ):
        with pytest.raises(ExternalServiceError):
            await stock_api._notify_pubsub_status_tranlog_async(TRANLOG, "received")

    client.post.assert_not_awaited()
    assert "failed to create a service token" in caplog.text
    assert "evt-391" in caplog.text


@pytest.mark.asyncio
async def test_the_acknowledgement_names_this_service_in_the_token_and_the_body():
    client, get_service_client = _fake_client()
    with patch.object(stock_api, "get_service_client", get_service_client):
        await stock_api._notify_pubsub_status_tranlog_async(TRANLOG, "received")

    kwargs = client.post.await_args.kwargs
    assert "X-API-Key" not in kwargs["headers"]
    token = kwargs["headers"]["Authorization"].removeprefix("Bearer ")
    claims = jwt.decode(token, common_settings.SECRET_KEY, algorithms=[common_settings.ALGORITHM])
    assert claims["tenant_id"] == "test-tenant"
    assert claims["service"] == "stock"
    assert kwargs["json"]["service"] == "stock"
