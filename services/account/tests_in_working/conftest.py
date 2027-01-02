# Copyright 2025 masa@kugel
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
# setup logging 

# Logging is set up before the other imports.
# ruff: noqa: E402
import logging
import logging.config
logging.config.fileConfig("app/logging.conf")

import os
import pytest
import pytest_asyncio
from dotenv import load_dotenv

@pytest.fixture(scope="session")
def set_env_vars():

    ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    dotenv_path=os.path.join(ROOT_DIR, ".env.test")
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
        os.environ["BASE_URL_ACCOUNT"] = "http://localhost:8000"
    else:
        os.environ["BASE_URL_ACCOUNT"] = f"https://account.{remote_server}"

    url = os.environ.get("BASE_URL_ACCOUNT")
    print(f"BASE_URL_ACCOUNT: {url}")

    os.environ["DB_NAME_PREFIX"] = "db_account"

    yield

    del os.environ["BASE_URL_ACCOUNT"]
    del os.environ["DB_NAME_PREFIX"]

@pytest_asyncio.fixture(scope="function")
async def init_test_database(set_env_vars):
    """
    Fixture to drop the test database before running tests
    This is useful to ensure a clean state for each test run
    """
    from kugel_common.database import database as db_helper

    db_helper.MONGODB_URI = os.environ.get("MONGODB_URI")

    db_client = await db_helper.get_client_async()
    target_db_name = f"{os.environ.get('DB_NAME_PREFIX')}_{os.environ.get('TENANT_ID')}"

    # drop the test database if it exists
    if target_db_name in await db_client.list_database_names():
        print(f"Dropping existing test database: {target_db_name}")
        await db_client.drop_database(target_db_name)
    else:
        print(f"No existing test database found: {target_db_name}")
    
    yield None

    await db_helper.close_client_async()

@pytest_asyncio.fixture(scope="function")
async def http_client(set_env_vars):
    from httpx import AsyncClient

    print("Setting up http client")
    base_url = os.environ.get("BASE_URL_ACCOUNT")
    async with AsyncClient(base_url=base_url) as client:
        yield client
    print("Closing http client")

@pytest_asyncio.fixture(scope="function")
async def cleanup_test_databases(set_env_vars):
    """
    Cleanup fixture that drops all test databases created during test execution
    This should be used as a dependency in tests that create additional tenant databases
    """
    from kugel_common.database import database as db_helper
    
    created_databases = []
    
    def register_database(db_name: str):
        """Register a database name for cleanup after test"""
        created_databases.append(db_name)
    
    yield register_database
    
    # Cleanup: Drop all registered databases
    if created_databases:
        try:
            db_client = await db_helper.get_client_async()
            for db_name in created_databases:
                print(f"Cleaning up test database: {db_name}")
                try:
                    await db_client.drop_database(db_name)
                except Exception as e:
                    print(f"Failed to drop database {db_name}: {e}")
        except Exception as e:
            print(f"Failed to get database client for cleanup: {e}")
        finally:
            try:
                await db_helper.close_client_async()
            except Exception as e:
                print(f"Failed to close database client: {e}")
