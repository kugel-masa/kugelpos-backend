# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.  # setup logging
# The environment and logging are set up before the other imports, which read them on import.
# ruff: noqa: E402
import logging
import logging.config

logging.config.fileConfig("app/logging.conf")

import os
import pytest

# Module-level env bootstrap: must run BEFORE any test file imports the
# service app so app.config.settings sees the correct DB_NAME_PREFIX /
# SECRET_KEY etc. on first load. pytest auto-discovery of tests/unit/
# would otherwise cache settings defaults before set_env_vars fires,
# leading to integration-tier flakes.
from dotenv import load_dotenv as _load_dotenv

_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
_load_dotenv(os.path.join(_ROOT_DIR, '.env.test'), override=True)
os.environ.setdefault("DB_NAME_PREFIX", "db_report")
# The tests run on the published development keys (issue #132).
os.environ.setdefault("ALLOW_INSECURE_DEV_SECRETS", "true")
# ...and on the published development Dapr app token (issue #134).
os.environ.setdefault("APP_API_TOKEN", "dev-app-api-token-for-development-only")
os.environ.setdefault("STORE_CODE", "5678")
os.environ.setdefault("TERMINAL_ID", f"{os.environ.get('TENANT_ID', 'T9999')}-5678-9")
import pytest_asyncio
from httpx import AsyncClient, Client
from kugel_common.utils.misc import get_app_time
from dotenv import load_dotenv
from unittest.mock import patch
from fastapi import status

# POST /accounts/register requires the tenant provisioning key (issue #138)
PROVISIONING_HEADERS = {
    "X-Provisioning-Key": os.environ.get(
        "TENANT_PROVISIONING_KEY", "dev-tenant-provisioning-key-for-development-only"
    )
}


def ensure_admin_user_exists(tenant_id: str, account_base_url: str):
    """
    Ensure admin user exists for the specified tenant.
    This function makes tests reproducible by registering the admin user if not exists.
    """
    with Client() as client:
        # First try to get a token to check if admin user exists
        token_url = f"{account_base_url}/api/v1/accounts/token"
        login_data = {"username": "admin", "password": "admin", "client_id": tenant_id}
        response = client.post(url=token_url, data=login_data)

        if response.status_code == status.HTTP_200_OK:
            print(f"Admin user already exists for tenant: {tenant_id}")
            return

        # If token fails, register the admin user
        print(f"Registering admin user for tenant: {tenant_id}")
        register_url = f"{account_base_url}/api/v1/accounts/register"
        register_data = {"username": "admin", "password": "admin", "tenant_id": tenant_id}
        response = client.post(url=register_url, json=register_data, headers=PROVISIONING_HEADERS)

        if response.status_code == status.HTTP_201_CREATED:
            print(f"Admin user registered successfully for tenant: {tenant_id}")
        else:
            response_data = response.json()
            print(f"Admin user registration response: {response_data}")


@pytest.fixture(scope="session")
def set_env_vars():

    ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    dotenv_path = os.path.join(ROOT_DIR, ".env.test")
    load_dotenv(dotenv_path=dotenv_path, override=True)

    is_local = os.getenv("LOCAL_TEST") == "True"
    remote_server = os.getenv("REMOTE_URL")
    tenant_id = os.getenv("TENANT_ID")

    print("")
    print("---------------------------")
    print(f"ROOT_DIR: {ROOT_DIR}")
    print(f"dotenv_path: {dotenv_path}")
    print(f"LOCAL_TEST: {is_local}")
    print(f"REMOTE_URL: {remote_server}")
    print(f"TENANT_ID: {tenant_id}")
    print("---------------------------")

    if is_local:
        print("Setting up local environment variables")
        print("is_local: ", is_local)
        os.environ["BASE_URL_REPORT"] = "http://localhost:8004"
        os.environ["BASE_URL_MASTER_DATA"] = "http://localhost:8002/api/v1"
        os.environ["BASE_URL_TERMINAL"] = "http://localhost:8001/api/v1"
        os.environ["BASE_URL_ACCOUNT"] = "http://localhost:8000"
        os.environ["TOKEN_URL"] = "http://localhost:8000/api/v1/accounts/token"
    else:
        print("Setting up remote environment variables")
        print("is_local: ", is_local)
        os.environ["BASE_URL_REPORT"] = f"https://report.{remote_server}"
        os.environ["BASE_URL_MASTER_DATA"] = f"https://master-data.{remote_server}/api/v1"
        os.environ["BASE_URL_TERMINAL"] = f"https://terminal.{remote_server}/api/v1"
        os.environ["BASE_URL_ACCOUNT"] = f"https://account.{remote_server}"
        os.environ["TOKEN_URL"] = f"https://account.{remote_server}/api/v1/accounts/token"

    print(f"BASE_URL_REPORT: {os.environ.get('BASE_URL_REPORT')}")

    # Ensure admin user exists before running tests
    account_base_url = os.environ.get("BASE_URL_ACCOUNT")
    ensure_admin_user_exists(tenant_id, account_base_url)

    os.environ["DB_NAME_PREFIX"] = "db_report"
    os.environ["STORE_CODE"] = "5678"
    os.environ["TERMINAL_NO"] = "5555"
    os.environ["TERMINAL_ID"] = f"{tenant_id}-5678-5555"
    os.environ["BUSINESS_DATE"] = get_app_time().strftime("%Y%m%d")

    from kugel_common.database import database as db_helper

    mongodb_uri = os.environ.get("MONGODB_URI")
    if not mongodb_uri:
        print("WARNING: MONGODB_URI not found in environment variables. Using default.")
        mongodb_uri = "mongodb://localhost:27017/"
    print(f"MONGODB_URI: {mongodb_uri}")
    db_helper.MONGODB_URI = mongodb_uri

    yield

    del os.environ["DB_NAME_PREFIX"]
    del os.environ["TOKEN_URL"]
    del os.environ["BASE_URL_REPORT"]
    del os.environ["BASE_URL_MASTER_DATA"]
    del os.environ["BASE_URL_TERMINAL"]
    del os.environ["BASE_URL_ACCOUNT"]
    del os.environ["STORE_CODE"]
    del os.environ["TERMINAL_NO"]
    del os.environ["TERMINAL_ID"]
    del os.environ["BUSINESS_DATE"]


@pytest_asyncio.fixture(scope="function")
async def http_client(set_env_vars):

    print("Setting up http client")
    base_url = os.environ.get("BASE_URL_REPORT")
    async with AsyncClient(base_url=base_url) as client:
        yield client
    print("Closing http client")


@pytest_asyncio.fixture(scope="function")
async def clean_test_data(set_env_vars):
    """
    Clean up test data before AND after each test to ensure test isolation.

    This fixture deletes all transaction logs for STORE001 before and after each test,
    ensuring that:
    1. Each test starts with a clean database state
    2. No test data is left behind that affects subsequent tests

    Usage:
        @pytest.mark.asyncio
        async def test_something(set_env_vars, clean_test_data):
            # Test will start with clean database
            ...

    WHY THIS IS NEEDED:
    - Tests can leave data behind that affects subsequent tests
    - Ensures each test is independent and reproducible
    - Prevents false positives/negatives from test data pollution
    """
    from kugel_common.database import database as db_helper

    # Setup: clean data before test
    tenant_id = os.environ.get("TENANT_ID")
    db_name = f"{os.environ.get('DB_NAME_PREFIX')}_{tenant_id}"
    db = await db_helper.get_db_async(db_name)

    # Get correct collection name from repository
    from app.models.repositories.tranlog_repository import TranlogRepository
    tran_repo = TranlogRepository(db, tenant_id)
    collection = db[tran_repo.collection_name]

    # Clean both environment variable store_code and hardcoded test store codes
    # Some tests use env var ("5678"), others use hardcoded values ("STORE001")
    store_code_env = os.environ.get("STORE_CODE")
    test_store_codes = [store_code_env, "STORE001"]

    # IMPORTANT: MongoDB stores fields in snake_case (tenant_id, store_code)
    # because we use model_dump() without by_alias=True
    total_deleted = 0
    for store_code in test_store_codes:
        delete_result = await collection.delete_many({
            "tenant_id": tenant_id,
            "store_code": store_code
        })
        total_deleted += delete_result.deleted_count
    print(f"[CLEANUP BEFORE] Deleted {total_deleted} test documents before test (store_codes: {test_store_codes})")

    yield

    # Teardown: clean data after test to prevent contamination of next test
    total_deleted_after = 0
    for store_code in test_store_codes:
        delete_result_after = await collection.delete_many({
            "tenant_id": tenant_id,
            "store_code": store_code
        })
        total_deleted_after += delete_result_after.deleted_count
    print(f"[CLEANUP AFTER] Deleted {total_deleted_after} test documents after test")


@pytest_asyncio.fixture(scope="function", autouse=True)
async def cleanup_database_connection(set_env_vars):
    """
    Automatically cleanup database connection after each test.

    This fixture solves the "Event loop is closed" error that occurs when
    running multiple async tests. The issue happens because:

    1. kugel_common.database.database uses a global singleton MongoDB client
    2. The client is tied to the event loop that created it
    3. When pytest creates a new event loop for the next test, the old client
       is still referenced in the global variable
    4. Attempting to use the old client with the new event loop causes
       "RuntimeError: Event loop is closed"

    This fixture ensures that after each test:
    - The database client is properly closed
    - The global client variable is reset to None
    - The next test will create a fresh client with the new event loop

    The 'autouse=True' parameter means this fixture runs automatically for
    every test function, even if not explicitly requested.
    """
    # Setup: runs before test
    yield

    # Teardown: runs after test
    try:
        from kugel_common.database import database as db_helper
        await db_helper.reset_client_async()
        print("Database connection cleaned up successfully")
    except Exception as e:
        print(f"Warning: Failed to cleanup database connection: {e}")


@pytest.fixture(scope="function", autouse=True)
def mock_locale():
    """Mock locale.setlocale to avoid locale errors in test environment."""
    with patch('locale.setlocale'):
        yield


# Tests never post to Slack (#230). The webhook stays out of the tests' .env
# files, but one exported in the shell, or read from services/.env when pytest
# runs there, would still reach slack_notifier, which reads it once at import.
# Blanked here for the settings, and per test on the module itself, so even a
# test that builds its own settings sends nothing; a test that wants a webhook
# patches slack_notifier.SLACK_WEBHOOK_URL itself, after this fixture.
os.environ["SLACK_WEBHOOK_URL"] = ""


@pytest.fixture(autouse=True)
def _no_real_slack(monkeypatch):
    try:
        from kugel_common.utils import slack_notifier
    except ImportError:  # a service without aiohttp cannot post to Slack at all
        return
    monkeypatch.setattr(slack_notifier, "SLACK_WEBHOOK_URL", "")
