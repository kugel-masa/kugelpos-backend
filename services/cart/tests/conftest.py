# Copyright 2025 masa@kugel
# kugelpos-oppe  # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.  # setup logging

# The environment and logging are set up before the other imports, which read them on import.
# ruff: noqa: E402
import logging
import logging.config

logging.config.fileConfig("app/logging.conf")

import os

# Module-level env bootstrap: must run BEFORE any test file imports the
# service app so app.config.settings sees the correct DB_NAME_PREFIX /
# SECRET_KEY etc. on first load. pytest auto-discovery of tests/unit/
# would otherwise cache settings defaults before set_env_vars fires,
# leading to integration-tier flakes.
from dotenv import load_dotenv as _load_dotenv

_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
_load_dotenv(os.path.join(_ROOT_DIR, '.env.test'), override=True)
os.environ.setdefault("DB_NAME_PREFIX", "db_cart")
# The tests run on the published development keys (issue #132).
os.environ.setdefault("ALLOW_INSECURE_DEV_SECRETS", "true")
os.environ.setdefault("STORE_CODE", "5678")
os.environ.setdefault("TERMINAL_ID", f"{os.environ.get('TENANT_ID', 'T9999')}-5678-9")
import pytest
import pytest_asyncio
from dotenv import load_dotenv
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
    from httpx import Client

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

    # Load cart's .env file first to get MONGODB_URI
    CART_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cart_env_path = os.path.join(CART_DIR, ".env")
    load_dotenv(dotenv_path=cart_env_path, override=False)

    # Then load .env.test from root directory
    ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    dotenv_path = os.path.join(ROOT_DIR, ".env.test")
    load_dotenv(dotenv_path=dotenv_path, override=True)

    is_local = os.getenv("LOCAL_TEST") == "True"
    remote_server = os.getenv("REMOTE_URL")
    tenant_id = os.getenv("TENANT_ID")

    print("")
    print("---------------------------")
    print(f"CART_DIR: {CART_DIR}")
    print(f"cart_env_path: {cart_env_path}")
    print(f"ROOT_DIR: {ROOT_DIR}")
    print(f"dotenv_path: {dotenv_path}")
    print(f"LOCAL_TEST: {is_local}")
    print(f"REMOTE_URL: {remote_server}")
    print(f"TENANT_ID: {tenant_id}")
    print(f"MONGODB_URI: {os.environ.get('MONGODB_URI')}")
    print("---------------------------")

    if is_local:
        os.environ["BASE_URL_CART"] = "http://localhost:8003"
        os.environ["BASE_URL_MASTER_DATA"] = "http://localhost:8002/api/v1"
        os.environ["BASE_URL_TERMINAL"] = "http://localhost:8001/api/v1"
        os.environ["BASE_URL_ACCOUNT"] = "http://localhost:8000"
        os.environ["TOKEN_URL"] = "http://localhost:8000/api/v1/accounts/token"
    else:
        os.environ["BASE_URL_CART"] = f"https://cart.{remote_server}"
        os.environ["BASE_URL_MASTER_DATA"] = f"https://master-data.{remote_server}/api/v1"
        os.environ["BASE_URL_TERMINAL"] = f"https://terminal.{remote_server}/api/v1"
        os.environ["BASE_URL_ACCOUNT"] = f"https://account.{remote_server}"
        os.environ["TOKEN_URL"] = f"https://account.{remote_server}/api/v1/accounts/token"

    os.environ["DB_NAME_PREFIX"] = "db_cart"
    os.environ["STORE_CODE"] = "5678"
    os.environ["TERMINAL_ID"] = f"{tenant_id}-5678-9"

    # Ensure admin user exists before getting token
    account_base_url = os.environ.get("BASE_URL_ACCOUNT")
    ensure_admin_user_exists(tenant_id, account_base_url)

    # get token from account service
    from httpx import Client

    token_url = os.environ.get("TOKEN_URL")
    login_data = {"username": "admin", "password": "admin", "client_id": tenant_id}
    with Client() as http_auth_client:
        response = http_auth_client.post(url=token_url, data=login_data)
    res = response.json()
    print(f"auth response: {res}")
    token = res.get("access_token")

    # Issue the terminal's API key: it is stored as a digest and cannot be read
    # back (issue #136). Issued once for the session; issuing again invalidates
    # it, so tests read API_KEY rather than issue their own.
    terminal_id = os.environ.get("TERMINAL_ID")
    header = {"Authorization": f"Bearer {token}"}
    terminal_url = f"{os.environ.get('BASE_URL_TERMINAL')}/terminals/{terminal_id}/api-key"
    with Client() as http_terminal_client:
        response = http_terminal_client.post(url=terminal_url, headers=header)
    res = response.json()
    print(f"terminal response: {res}")
    api_key = res.get("data").get("apiKey")
    print(f"api_key: {api_key}")

    # replace API_KEY
    os.environ["API_KEY"] = api_key

    from kugel_common.database import database as db_helper

    db_helper.MONGODB_URI = os.environ.get("MONGODB_URI")

    yield

    del os.environ["BASE_URL_CART"]
    del os.environ["DB_NAME_PREFIX"]
    del os.environ["TOKEN_URL"]
    del os.environ["BASE_URL_MASTER_DATA"]
    del os.environ["BASE_URL_TERMINAL"]
    del os.environ["BASE_URL_ACCOUNT"]
    del os.environ["STORE_CODE"]
    del os.environ["TERMINAL_ID"]
    del os.environ["API_KEY"]


@pytest_asyncio.fixture(scope="function")
async def http_client(set_env_vars):
    from httpx import AsyncClient, Timeout

    print("Setting up http client")
    base_url = os.environ.get("BASE_URL_CART")
    timeout = Timeout(timeout=None)  # Corrected the timeout parameter
    async with AsyncClient(base_url=base_url, timeout=timeout) as client:
        yield client
    print("Closing http client")


@pytest.fixture(autouse=True)
def _closed_cart_store_breaker():
    """The cart-store breaker is process-wide: every test starts with it closed,
    so one test's simulated Redis outage does not decide where the next test's
    carts are created."""
    from app.models.repositories.cart_repository import reset_cart_store_breaker

    reset_cart_store_breaker()
    yield
    reset_cart_store_breaker()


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
