# Copyright 2026 masa@kugel
"""The store's terminals are read page by page (issue #305)."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.repositories.terminal_info_web_repository import TerminalInfoWebRepository


def _client(total):
    async def get(endpoint, params, headers):
        # As the terminal service answers since #305: limit=0 is refused
        assert 1 <= params["limit"] <= 1000
        first = (params["page"] - 1) * params["limit"] + 1
        numbers = range(first, min(total, first + params["limit"] - 1) + 1)
        return {"data": [{"tenantId": "T1", "storeCode": "S1", "terminalNo": n} for n in numbers]}

    client = MagicMock(get=AsyncMock(side_effect=get))
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=client)
    manager.__aexit__ = AsyncMock(return_value=False)
    return client, manager


@pytest.mark.asyncio
@pytest.mark.parametrize("total,calls", [(0, 1), (3, 1), (1000, 2), (2001, 3)])
async def test_every_terminal_is_read_once(total, calls):
    client, manager = _client(total)
    with patch("app.models.repositories.terminal_info_web_repository.get_service_client", return_value=manager):
        terminals = await TerminalInfoWebRepository("T1", "S1", token="t").get_terminal_info_list_async()
    assert [t.terminal_no for t in terminals] == list(range(1, total + 1))
    assert client.get.await_count == calls
