# Copyright 2026 masa@kugel
"""Every list endpoint bounds limit and page, and refuses a malformed sort, with 422 (issue #305)."""
import importlib
import pkgutil

import pytest
from fastapi.testclient import TestClient

import app.api.v1 as api_v1
from app.main import app as service

LISTS = [
    "/api/v1/tenants/{tenant_id}/categories",
    "/api/v1/tenants/{tenant_id}/item_books",
    "/api/v1/tenants/{tenant_id}/items",
    "/api/v1/tenants/{tenant_id}/stores/{store_code}/items",
    "/api/v1/tenants/{tenant_id}/payments",
    "/api/v1/tenants/{tenant_id}/promotions",
    "/api/v1/tenants/{tenant_id}/settings",
    "/api/v1/tenants/{tenant_id}/staff",
    "/api/v1/tenants/{tenant_id}/taxes",
]

BAD = [
    {"limit": 0},
    {"limit": -1},
    {"limit": 1001},
    {"page": 0},
    {"page": -1},
    {"sort": "a"},
    {"sort": "a:x"},
    {"sort": "is_deleted:x"},
    {"sort": "is_deleted:1,"},
    {"sort": "no_such_field:1"},
]


@pytest.fixture
def client():
    # Anyone is let in, so that the parameters are all that can be refused
    saved = dict(service.dependency_overrides)
    modules = [importlib.import_module(f"app.api.v1.{m.name}") for m in pkgutil.iter_modules(api_v1.__path__)]
    for router in [m.router for m in modules if hasattr(m, "router")]:
        for route in router.routes:
            for dependency in route.dependant.dependencies:
                if not getattr(dependency.call, "__name__", "").startswith("parse_sort"):
                    service.dependency_overrides[dependency.call] = lambda: "T1"
    # Not entered as a context manager: startup would connect to the database
    yield TestClient(service, raise_server_exceptions=False)
    service.dependency_overrides = saved


@pytest.mark.parametrize("params", BAD, ids=str)
@pytest.mark.parametrize("path", LISTS)
def test_a_parameter_out_of_bounds_is_refused(client, path, params):
    url = path.format(tenant_id="T1", store_code="S1", terminal_no=1)
    required = {"report_scope": "flash", "report_type": "sales", "business_date": "20260101", "store_code": "S1"}
    response = client.get(url, params={**required, **params})
    assert response.status_code == 422, response.text
    assert list(params)[0] in response.text


def test_no_list_is_left_out():
    """A route taking limit and sort is a list; each of them is checked above."""
    found = {
        path
        for path, operations in service.openapi()["paths"].items()
        if {"limit", "sort"} <= {p["name"] for p in operations.get("get", {}).get("parameters", [])}
    }
    assert found == set(LISTS)
