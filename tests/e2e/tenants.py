# Copyright 2026 masa@kugel
"""The tenants this suite creates, and the removal of their databases (#340).

Every test takes its tenant from ``new_tenant_id``, which notes the database names
right then. The session's teardown drops those names and no others, so it cannot
point at a database the suite did not create.

Registering goes through ``register_admin``. Account answers a tenant ID that is
taken by making a tenant under an ID of its own choosing, whose database nobody
would know to drop.
"""

import time
import uuid

# DB_NAME_PREFIX of each service in services/docker-compose.yaml
DB_NAME_PREFIXES = ("db_account", "db_terminal", "db_master", "db_cart", "db_report", "db_journal", "db_stock")

# Every service buffers its request log and writes it up to 5 seconds later
# (kugel_common.middleware.request_log_buffer), which makes a dropped database again.
LATE_WRITE_SECONDS = 7.0

_created: list[str] = []
_registered: set[str] = set()


def _note(tenant_id: str) -> None:
    _created.extend(f"{db_prefix}_{tenant_id}" for db_prefix in DB_NAME_PREFIXES)


def new_tenant_id(prefix: str, length: int = 8) -> str:
    """A fresh tenant ID: ``prefix`` and ``length`` random hex digits."""
    tenant_id = prefix + uuid.uuid4().hex[:length].upper()
    _note(tenant_id)
    return tenant_id


def register_admin(client, headers: dict, tenant_id: str, password: str = "admin") -> None:
    """
    Register the tenant with its ``admin`` user, once however often it is called.

    The tenant ID in the answer is noted too when it is not the one asked for.

    Args:
        client: An httpx Client on the account service
        headers: The provisioning key header
        tenant_id: The tenant to register
        password: The admin's password
    """
    if tenant_id in _registered:
        return
    resp = client.post("/api/v1/accounts/register", headers=headers, json={
        "username": "admin", "password": password, "tenant_id": tenant_id,
    })
    if resp.status_code != 201:
        return  # The caller's login fails and says so
    _registered.add(tenant_id)
    answered = resp.json()["data"]["tenantId"]
    if answered != tenant_id:
        _note(answered)


def drop_created_databases(client, existed_before: set[str]) -> list[str]:
    """
    Drop the databases of the tenants handed out so far, and once more those that a
    late request log made again.

    Args:
        client: A pymongo MongoClient
        existed_before: Databases from before the session. They are kept even when a
            random tenant ID happened to match one.

    Returns:
        The names dropped
    """
    names = [name for name in _created if name not in existed_before]
    _created.clear()
    for name in names:
        client.drop_database(name)
    if names:
        time.sleep(LATE_WRITE_SECONDS)
        for name in set(names) & set(client.list_database_names()):
            client.drop_database(name)
    return names
