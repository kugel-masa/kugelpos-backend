# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.  # setup logging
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
os.environ.setdefault("DB_NAME_PREFIX", "db_journal")
# The tests run on the published development keys (issue #132).
os.environ.setdefault("ALLOW_INSECURE_DEV_SECRETS", "true")
# ...and on the published development Dapr app token (issue #134).
os.environ.setdefault("APP_API_TOKEN", "dev-app-api-token-for-development-only")
os.environ.setdefault("STORE_CODE", "5678")
os.environ.setdefault("TERMINAL_ID", f"{os.environ.get('TENANT_ID', 'T9999')}-5678-9")
import pytest
import pytest_asyncio
from httpx import AsyncClient
from dotenv import load_dotenv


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
        os.environ["BASE_URL_JOURNAL"] = "http://localhost:8005"
        os.environ["BASE_URL_MASTER_DATA"] = "http://localhost:8002/api/v1"
        os.environ["BASE_URL_TERMINAL"] = "http://localhost:8001/api/v1"
        os.environ["TOKEN_URL"] = "http://localhost:8000/api/v1/accounts/token"
    else:
        os.environ["BASE_URL_JOURNAL"] = f"https://journal.{remote_server}"
        os.environ["BASE_URL_MASTER_DATA"] = f"https://master-data.{remote_server}/api/v1"
        os.environ["BASE_URL_TERMINAL"] = f"https://terminal.{remote_server}/api/v1"
        os.environ["TOKEN_URL"] = f"https://account.{remote_server}/api/v1/accounts/token"

    os.environ["DB_NAME_PREFIX"] = "db_journal"
    os.environ["STORE_CODE"] = "5678"
    os.environ["TERMINAL_NO"] = "9999"

    from kugel_common.database import database as db_helper

    db_helper.MONGODB_URI = os.environ.get("MONGODB_URI")

    yield

    # del os.environ["MONGODB_URI"]
    del os.environ["TOKEN_URL"]
    del os.environ["BASE_URL_JOURNAL"]
    del os.environ["BASE_URL_MASTER_DATA"]
    del os.environ["BASE_URL_TERMINAL"]
    del os.environ["DB_NAME_PREFIX"]
    del os.environ["STORE_CODE"]
    del os.environ["TERMINAL_NO"]


@pytest_asyncio.fixture(scope="function")
async def http_client(set_env_vars):

    print("Setting up http client")
    base_url = os.environ.get("BASE_URL_JOURNAL")
    async with AsyncClient(base_url=base_url) as client:
        yield client
    print("Closing http client")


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
