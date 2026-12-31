# Copyright 2026 masa@kugel
"""A setting resolved for one terminal is cached for that terminal only.

master-data's ``/settings/{name}/value`` returns the value already resolved for
the terminal in the request, so a cached value must not be served to another
terminal of the same store. The list lookup (``__all__``) returns every value
before resolving and stays shared by the store.
"""
from typing import Any, Optional
from unittest.mock import AsyncMock, patch

import pytest

from kugel_common.models.documents.staff_master_document import StaffMasterDocument
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from kugel_common.utils.cache.in_memory_cache_backend import InMemoryCacheBackend

from app.models.repositories.abstract_master_data_repository import (
    AbstractMasterDataRepository,
)
from app.models.repositories.settings_master_web_repository import (
    SettingsMasterWebRepository,
)

TENANT = "T001"
STORE = "S001"
SETTING = "RECEIPT_NO_START_VALUE"
POOLED_CLIENT = "app.models.repositories.settings_master_web_repository.get_pooled_client"


class FakeMasterDataClient:
    """Answers like master-data: a value per terminal, else the store value."""

    def __init__(self, store_value: Any, terminal_values: Optional[dict[int, Any]] = None) -> None:
        self.store_value = store_value
        self.terminal_values: dict[int, Any] = terminal_values or {}
        self.value_calls: list[int] = []
        self.list_calls = 0

    async def get(self, endpoint: str, params: dict, headers: dict) -> dict:
        if endpoint.endswith("/value"):
            terminal_no = params["terminal_no"]
            self.value_calls.append(terminal_no)
            return {"data": {"value": self.terminal_values.get(terminal_no, self.store_value)}}
        self.list_calls += 1
        return {"success": True, "data": [{"name": SETTING, "default_value": str(self.store_value)}]}


def _make_repo(
    terminal_no: int, cache_backend: Optional[InMemoryCacheBackend], store_code: str = STORE
) -> SettingsMasterWebRepository:
    # A new instance per lookup, as cart builds one per request; the session
    # snapshot of an instance must not hide what the shared cache returns.
    terminal_info = TerminalInfoDocument(
        tenant_id=TENANT,
        store_code=store_code,
        terminal_no=terminal_no,
        terminal_id=f"{TENANT}-{store_code}-{terminal_no}",
        api_key="test-api-key",
        business_date="20260101",
        staff=StaffMasterDocument(id="staff01", name="Test Staff"),
    )
    return SettingsMasterWebRepository(
        tenant_id=TENANT,
        terminal_info=terminal_info,
        cache_backend=cache_backend,
        store_code=store_code,
        terminal_no=terminal_no,
    )


async def _value_for(
    client: FakeMasterDataClient,
    terminal_no: int,
    cache_backend: Optional[InMemoryCacheBackend],
    store_code: str = STORE,
) -> Any:
    with patch(POOLED_CLIENT, AsyncMock(return_value=client)):
        doc = await _make_repo(terminal_no, cache_backend, store_code).get_settings_value_by_name_async(SETTING)
    assert doc is not None
    return doc.default_value


@pytest.mark.asyncio
@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
async def test_terminals_in_one_store_each_get_their_own_value(order: tuple[int, int]) -> None:
    client = FakeMasterDataClient(store_value="1", terminal_values={1: "1", 2: "5001"})
    cache = InMemoryCacheBackend()
    expected = {1: "1", 2: "5001"}

    for terminal_no in order:
        assert await _value_for(client, terminal_no, cache) == expected[terminal_no]
    # Asked again, each terminal still gets its own value, now from the cache.
    for terminal_no in order:
        assert await _value_for(client, terminal_no, cache) == expected[terminal_no]

    assert client.value_calls == list(order)


@pytest.mark.asyncio
async def test_second_lookup_from_same_terminal_is_served_from_cache() -> None:
    client = FakeMasterDataClient(store_value="1", terminal_values={2: "5001"})
    cache = InMemoryCacheBackend()

    assert await _value_for(client, 2, cache) == "5001"
    assert await _value_for(client, 2, cache) == "5001"

    assert client.value_calls == [2]


@pytest.mark.asyncio
async def test_setting_with_only_a_store_value_gives_both_terminals_that_value() -> None:
    client = FakeMasterDataClient(store_value="100")
    cache = InMemoryCacheBackend()

    assert await _value_for(client, 1, cache) == "100"
    assert await _value_for(client, 2, cache) == "100"
    assert await _value_for(client, 1, cache) == "100"
    assert await _value_for(client, 2, cache) == "100"


@pytest.mark.asyncio
async def test_cache_disabled_fetches_each_terminal_value_every_time() -> None:
    client = FakeMasterDataClient(store_value="1", terminal_values={1: "1", 2: "5001"})

    assert await _value_for(client, 1, None) == "1"
    assert await _value_for(client, 2, None) == "5001"
    assert await _value_for(client, 1, None) == "1"
    assert await _value_for(client, 2, None) == "5001"

    assert client.value_calls == [1, 2, 1, 2]


@pytest.mark.asyncio
async def test_same_terminal_number_in_another_store_has_its_own_entry() -> None:
    client_s1 = FakeMasterDataClient(store_value="1")
    client_s2 = FakeMasterDataClient(store_value="9001")
    cache = InMemoryCacheBackend()

    assert await _value_for(client_s1, 1, cache, store_code="S001") == "1"
    assert await _value_for(client_s2, 1, cache, store_code="S002") == "9001"


@pytest.mark.asyncio
async def test_invalidating_store_settings_clears_every_terminal_entry() -> None:
    # The cache-invalidation endpoint bumps the store's generation counter.
    client = FakeMasterDataClient(store_value="1", terminal_values={1: "1", 2: "5001"})
    cache = InMemoryCacheBackend()
    assert await _value_for(client, 1, cache) == "1"
    assert await _value_for(client, 2, cache) == "5001"

    client.terminal_values = {1: "101", 2: "6001"}
    gen_key = AbstractMasterDataRepository.build_generation_key(
        TENANT, STORE, SettingsMasterWebRepository.cache_namespace
    )
    assert await cache.increment(gen_key) == 1

    assert await _value_for(client, 1, cache) == "101"
    assert await _value_for(client, 2, cache) == "6001"
    assert client.value_calls == [1, 2, 1, 2]


@pytest.mark.asyncio
async def test_invalidate_all_from_one_terminal_clears_every_terminal_entry() -> None:
    client = FakeMasterDataClient(store_value="1", terminal_values={1: "1", 2: "5001"})
    cache = InMemoryCacheBackend()
    assert await _value_for(client, 1, cache) == "1"
    assert await _value_for(client, 2, cache) == "5001"

    client.terminal_values = {1: "101", 2: "6001"}
    await _make_repo(1, cache).invalidate_all()

    assert await _value_for(client, 2, cache) == "6001"
    assert await _value_for(client, 1, cache) == "101"


@pytest.mark.asyncio
async def test_list_lookup_stays_shared_by_the_store() -> None:
    client = FakeMasterDataClient(store_value="1", terminal_values={2: "5001"})
    cache = InMemoryCacheBackend()

    with patch(POOLED_CLIENT, AsyncMock(return_value=client)):
        first = await _make_repo(1, cache).get_all_settings_async()
        second = await _make_repo(2, cache).get_all_settings_async()

    assert [d.name for d in first] == [SETTING]
    assert [d.model_dump() for d in second] == [d.model_dump() for d in first]
    assert client.list_calls == 1
