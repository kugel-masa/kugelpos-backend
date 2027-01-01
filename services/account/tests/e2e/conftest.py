# Copyright 2026 masa@kugel
"""E2E test conftest for account service.

Drives the live account service (HTTP at BASE_URL_ACCOUNT) — the full
docker-compose stack must be running. Tests under this directory are
auto-marked with `e2e`.
"""
import asyncio
import os

import pytest
import pytest_asyncio
from httpx import AsyncClient, Timeout


@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def _setup_account_db(set_env_vars):
    """Drop the account test DB once per session for e2e isolation, and at the end the
    databases of the tenants the tests created (#340)."""
    from kugel_common.database import database as db_helper

    from tests.e2e.tenants import LATE_WRITE_SECONDS, created_databases

    db_client = await db_helper.get_client_async()
    target_db_name = f"{os.environ.get('DB_NAME_PREFIX')}_{os.environ.get('TENANT_ID')}"
    print(f"[e2e setup] Dropping database: {target_db_name}")
    await db_client.drop_database(target_db_name)
    await db_helper.close_client_async()
    yield
    db_client = await db_helper.get_client_async()
    for name in created_databases:
        await db_client.drop_database(name)
    if created_databases:
        # A request log written late makes a dropped database again
        await asyncio.sleep(LATE_WRITE_SECONDS)
        for name in set(created_databases) & set(await db_client.list_database_names()):
            await db_client.drop_database(name)
    await db_helper.close_client_async()


@pytest_asyncio.fixture(autouse=True)
async def _reset_db_client_per_test(_setup_account_db):
    yield
    from kugel_common.database import database as db_helper
    try:
        await db_helper.reset_client_async()
    except Exception:
        pass


@pytest_asyncio.fixture(scope="function")
async def http_client(_reset_db_client_per_test):
    """AsyncClient pointed at the running account service."""
    base_url = os.environ.get("BASE_URL_ACCOUNT", "http://localhost:8000")
    async with AsyncClient(base_url=base_url, timeout=Timeout(timeout=None)) as client:
        yield client


def pytest_collection_modifyitems(config, items):
    """Auto-mark every test in this directory with `e2e`."""
    this_dir = os.path.dirname(os.path.abspath(__file__))
    for item in items:
        if str(item.fspath).startswith(this_dir):
            item.add_marker(pytest.mark.e2e)
