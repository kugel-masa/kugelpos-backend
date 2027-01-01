# Copyright 2026 masa@kugel
"""The list endpoints' limit, page and sort parameters (issue #305)."""
from types import SimpleNamespace

import pytest
from fastapi import Depends, FastAPI, Query
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient

from kugel_common.utils.list_query import MAX_LIST_LIMIT, MAX_SORT_LENGTH, make_sort_parser, sort_in_memory

parse_sort = make_sort_parser(("code", "name"), default=[("code", -1)])


def _client():
    app = FastAPI()

    @app.get("/list")
    async def get_list(
        limit: int = Query(100, ge=1, le=MAX_LIST_LIMIT),
        page: int = Query(1, ge=1),
        sort: list[tuple[str, int]] = Depends(parse_sort),
    ):
        return {"limit": limit, "page": page, "sort": sort}

    return TestClient(app, raise_server_exceptions=False)


def test_the_default_order_is_used_when_none_is_named():
    assert parse_sort(sort=None) == [("code", -1), ("_id", 1)]


def test_the_named_order_ends_with_a_tie_breaker():
    assert parse_sort(sort="name:1,code:-1") == [("name", 1), ("code", -1), ("_id", 1)]


def test_a_sort_by_a_unique_field_needs_no_tie_breaker():
    parse = make_sort_parser(("code", "name"), default=[("code", 1)], unique_field="code")
    assert parse(sort=None) == [("code", 1)]
    assert parse(sort="name:1,code:-1") == [("name", 1), ("code", -1)]
    assert parse(sort="name:1") == [("name", 1), ("_id", 1)]


def test_an_indexed_default_is_passed_on_as_it_is():
    parse = make_sort_parser(("code", "name"), default=[("code", 1)], default_is_indexed=True)
    assert parse(sort=None) == [("code", 1)]
    assert parse(sort="code:1") == [("code", 1), ("_id", 1)]


@pytest.mark.parametrize(
    "sort",
    ["", "code", "code:", "code:x", "code:0", "code:2", "code:+1", "code: 1", "code:1:1", "code:1,", ":1", "pin:1", "$where:1", "_id:1"],
)
def test_a_malformed_or_unknown_sort_is_refused(sort):
    with pytest.raises(RequestValidationError):
        parse_sort(sort=sort)
    assert _client().get("/list", params={"sort": sort}).status_code == 422


def test_an_overlong_sort_is_refused():
    long_sort = ",".join(["code:1"] * (MAX_SORT_LENGTH // 7 + 1))
    assert len(long_sort) > MAX_SORT_LENGTH
    assert _client().get("/list", params={"sort": long_sort}).status_code == 422


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": -1}, {"limit": 1001}, {"page": 0}, {"page": -1}])
def test_limit_and_page_out_of_range_are_refused(params):
    assert _client().get("/list", params=params).status_code == 422


@pytest.mark.parametrize("params", [{"limit": 1}, {"limit": 1000}, {"page": 1}, {"sort": "name:-1"}])
def test_limit_page_and_sort_in_range_are_accepted(params):
    assert _client().get("/list", params=params).status_code == 200


def test_sorting_in_memory_puts_a_missing_value_first():
    rows = [SimpleNamespace(name="b"), SimpleNamespace(name=None), SimpleNamespace(name="a")]
    assert [r.name for r in sort_in_memory(rows, [("name", 1), ("_id", 1)])] == [None, "a", "b"]
    assert [r.name for r in sort_in_memory(rows, [("name", -1), ("_id", 1)])] == ["b", "a", None]
    assert sort_in_memory(rows, None) == rows
