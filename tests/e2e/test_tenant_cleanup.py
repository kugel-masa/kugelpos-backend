# Copyright 2026 masa@kugel
"""The teardown drops the databases this suite created, and only those (#340)."""

from . import tenants


class _Client:
    def __init__(self):
        self.dropped = []

    def drop_database(self, name):
        self.dropped.append(name)


def test_only_the_recorded_databases_are_dropped(monkeypatch):
    monkeypatch.setattr(tenants, "_created", [])
    client = _Client()
    first, second = tenants.new_tenant_id("AAA"), tenants.new_tenant_id("BBB", length=3)
    assert (len(first), len(second)) == (11, 6)

    # A database from before the session, under an ID that was then handed out again
    dropped = tenants.drop_created_databases(client, existed_before={f"db_cart_{second}", "db_cart_T0001"})

    expected = {f"{prefix}_{tenant}" for prefix in tenants.DB_NAME_PREFIXES for tenant in (first, second)}
    assert set(client.dropped) == set(dropped) == expected - {f"db_cart_{second}"}


def test_nothing_is_dropped_when_no_tenant_was_created(monkeypatch):
    monkeypatch.setattr(tenants, "_created", [])
    client = _Client()

    assert tenants.drop_created_databases(client, existed_before={"db_cart_T0001"}) == []
    assert client.dropped == []
