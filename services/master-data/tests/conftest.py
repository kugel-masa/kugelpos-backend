# Copyright 2025 masa@kugel
# The environment and logging are set up before the other imports, which read them on import.
# ruff: noqa: E402
import logging
import logging.config
import os

# Module-level env bootstrap: must run BEFORE any test file imports the
# master-data app. Otherwise app.config.settings caches the default
# DB_NAME_PREFIX ("db_master_data") on first import, and the running
# in-process app writes to db_master_data_<tenant> while the test
# fixtures drop db_master_<tenant> — causing duplicate-key collisions
# on test re-runs once unit tests are also in pytest's discovery scope.
from dotenv import load_dotenv as _load_dotenv

_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
_load_dotenv(os.path.join(_ROOT_DIR, ".env.test"), override=True)
os.environ.setdefault("DB_NAME_PREFIX", "db_master")
# The tests run on the published development keys (issue #132).
os.environ.setdefault("ALLOW_INSECURE_DEV_SECRETS", "true")
os.environ.setdefault("STORE_CODE", "5678")
os.environ.setdefault(
    "TERMINAL_ID", f"{os.environ.get('TENANT_ID', 'T9999')}-5678-9"
)

logging.config.fileConfig("app/logging.conf")

import pytest
import pytest_asyncio
from dotenv import load_dotenv

# POST /accounts/register requires the tenant provisioning key (issue #138)
PROVISIONING_HEADERS = {
    "X-Provisioning-Key": os.environ.get(
        "TENANT_PROVISIONING_KEY", "dev-tenant-provisioning-key-for-development-only"
    )
}


async def ensure_admin_user_exists(tenant_id: str, account_base_url: str):
    """
    Ensure admin user exists for the specified tenant.
    This function makes tests reproducible by registering the admin user if not exists.
    """
    from httpx import AsyncClient
    from fastapi import status

    async with AsyncClient() as client:
        # First try to get a token to check if admin user exists
        token_url = f"{account_base_url}/api/v1/accounts/token"
        login_data = {"username": "admin", "password": "admin", "client_id": tenant_id}
        response = await client.post(url=token_url, data=login_data)

        if response.status_code == status.HTTP_200_OK:
            print(f"Admin user already exists for tenant: {tenant_id}")
            return

        # If token fails, register the admin user
        print(f"Registering admin user for tenant: {tenant_id}")
        register_url = f"{account_base_url}/api/v1/accounts/register"
        register_data = {"username": "admin", "password": "admin", "tenant_id": tenant_id}
        response = await client.post(url=register_url, json=register_data, headers=PROVISIONING_HEADERS)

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
        os.environ["BASE_URL_MASTER_DATA"] = "http://localhost:8002"
        os.environ["BASE_URL_TERMINAL"] = "http://localhost:8001/api/v1"
        os.environ["BASE_URL_ACCOUNT"] = "http://localhost:8000"
        os.environ["TOKEN_URL"] = "http://localhost:8000/api/v1/accounts/token"
    else:
        os.environ["BASE_URL_MASTER_DATA"] = f"https://master-data.{remote_server}"
        os.environ["BASE_URL_TERMINAL"] = f"https://terminal.{remote_server}/api/v1"
        os.environ["BASE_URL_ACCOUNT"] = f"https://account.{remote_server}"
        os.environ["TOKEN_URL"] = f"https://account.{remote_server}/api/v1/accounts/token"

    os.environ["DB_NAME_PREFIX"] = "db_master"
    os.environ["STORE_CODE"] = "5678"
    os.environ["MANAGEMENT"] = "admin"

    from kugel_common.database import database as db_helper

    db_helper.MONGODB_URI = os.environ.get("MONGODB_URI")

    yield

    del os.environ["DB_NAME_PREFIX"]
    del os.environ["TOKEN_URL"]
    del os.environ["BASE_URL_MASTER_DATA"]
    del os.environ["BASE_URL_TERMINAL"]
    del os.environ["BASE_URL_ACCOUNT"]
    del os.environ["STORE_CODE"]
    del os.environ["MANAGEMENT"]


@pytest_asyncio.fixture(scope="function")
async def setup_auth(set_env_vars):
    """
    Ensure admin user exists before running tests that require authentication.
    This fixture should be used by tests that need to authenticate with the account service.
    """
    tenant_id = os.environ.get("TENANT_ID")
    account_base_url = os.environ.get("BASE_URL_ACCOUNT")
    await ensure_admin_user_exists(tenant_id, account_base_url)
    yield


@pytest_asyncio.fixture(scope="function")
async def http_client(set_env_vars, setup_auth):
    from httpx import AsyncClient

    print("Setting up http client for external API")
    base_url = os.environ.get("BASE_URL_MASTER_DATA")
    async with AsyncClient(base_url=base_url) as client:
        yield client
    print("Closing http client for external API")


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
