# Copyright 2026 masa@kugel
"""Databases of the tenants these tests create, dropped at the session's end (#340)."""

import os

created_databases: list[str] = []


def note_tenant(tenant_id: str) -> str:
    """Note the tenant's database for removal, and give the ID back."""
    created_databases.append(f"{os.environ['DB_NAME_PREFIX']}_{tenant_id}")
    return tenant_id
