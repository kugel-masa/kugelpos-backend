# Copyright 2026 masa@kugel
"""The teardown drops the databases this suite created, and only those (#340)."""

import httpx
import pytest

from . import tenants


class _Client:
    """A MongoClient that notes the drops. ``remade`` come back after the first drop."""

    def __init__(self, remade=()):
        self.dropped = []
        self.remade = list(remade)

    def drop_database(self, name):
        self.dropped.append(name)

    def list_database_names(self):
        return ["admin", "db_cart_T0001", *self.remade]


class _Account:
    """An account service that answers with the given tenant IDs, one per call."""

    def __init__(self, *answers):
        self.answers = list(answers)

    def post(self, path, headers, json):
        return httpx.Response(201, json={"data": {"tenantId": self.answers.pop(0)}})


@pytest.fixture(autouse=True)
def _own_records(monkeypatch):
    """Leave the records of the running session alone, and do not wait."""
    monkeypatch.setattr(tenants, "_created", [])
    monkeypatch.setattr(tenants, "_registered", set())
    monkeypatch.setattr(tenants, "LATE_WRITE_SECONDS", 0)


def test_only_the_recorded_databases_are_dropped():
    client = _Client()
    first, second = tenants.new_tenant_id("AAA"), tenants.new_tenant_id("BBB", length=3)
    assert (len(first), len(second)) == (11, 6)

    # A database from before the session, under an ID that was then handed out again
    dropped = tenants.drop_created_databases(client, existed_before={f"db_cart_{second}", "db_cart_T0001"})

    expected = {f"{prefix}_{tenant}" for prefix in tenants.DB_NAME_PREFIXES for tenant in (first, second)}
    assert set(client.dropped) == set(dropped) == expected - {f"db_cart_{second}"}


def test_nothing_is_dropped_when_no_tenant_was_created():
    client = _Client()

    assert tenants.drop_created_databases(client, existed_before={"db_cart_T0001"}) == []
    assert client.dropped == []


def test_a_database_made_again_after_the_drop_is_dropped_again():
    tenant = tenants.new_tenant_id("AAA")
    client = _Client(remade=[f"db_account_{tenant}"])

    tenants.drop_created_databases(client, existed_before={"db_cart_T0001"})

    assert client.dropped.count(f"db_account_{tenant}") == 2
    assert client.dropped.count(f"db_cart_{tenant}") == 1
    assert "db_cart_T0001" not in client.dropped


def test_a_tenant_is_registered_once():
    tenant = tenants.new_tenant_id("AAA")
    account = _Account(tenant)  # a second call would find no answer left

    tenants.register_admin(account, {}, tenant)
    tenants.register_admin(account, {}, tenant)

    assert account.answers == []


def test_the_tenant_account_made_under_another_id_is_dropped_too():
    tenant = tenants.new_tenant_id("AAA")
    tenants.register_admin(_Account("B5744"), {}, tenant)
    client = _Client()

    tenants.drop_created_databases(client, existed_before=set())

    assert {f"db_account_{tenant}", "db_account_B5744"} <= set(client.dropped)
