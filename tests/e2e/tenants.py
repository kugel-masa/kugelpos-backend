# Copyright 2026 masa@kugel
"""The tenants this suite creates, and the removal of their databases (#340).

Every test takes its tenant from ``new_tenant_id``, which notes the database names
right then. The session's teardown drops those names and no others, so it cannot
point at a database the suite did not create.
"""

import uuid

# DB_NAME_PREFIX of each service in services/docker-compose.yaml
DB_NAME_PREFIXES = ("db_account", "db_terminal", "db_master", "db_cart", "db_report", "db_journal", "db_stock")

_created: list[str] = []


def new_tenant_id(prefix: str, length: int = 8) -> str:
    """A fresh tenant ID: ``prefix`` and ``length`` random hex digits."""
    tenant_id = prefix + uuid.uuid4().hex[:length].upper()
    _created.extend(f"{db_prefix}_{tenant_id}" for db_prefix in DB_NAME_PREFIXES)
    return tenant_id


def drop_created_databases(client, existed_before: set[str]) -> list[str]:
    """
    Drop the databases of the tenants handed out so far.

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
    return names
