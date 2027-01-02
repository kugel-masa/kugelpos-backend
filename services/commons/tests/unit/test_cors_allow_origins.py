# Copyright 2027 masa@kugel
"""CORS_ALLOW_ORIGINS: what it accepts, and what a browser is then answered (issue #199)."""
import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from pydantic import ValidationError

from kugel_common.config.settings_http import HttpRequestSettings


@pytest.fixture(autouse=True)
def _unset(monkeypatch):
    monkeypatch.delenv("CORS_ALLOW_ORIGINS", raising=False)


def _origins(monkeypatch, value):
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", value)
    return HttpRequestSettings().cors_allow_origin_list


def test_any_origin_is_allowed_unless_set():
    assert HttpRequestSettings().cors_allow_origin_list == ["*"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("*", ["*"]),
        (" * ", ["*"]),
        ("https://pos.example.com", ["https://pos.example.com"]),
        ("https://POS.example.com , http://localhost:3000,", ["https://pos.example.com", "http://localhost:3000"]),
        ("http://192.168.1.10:8080", ["http://192.168.1.10:8080"]),
        ("http://[::1]:3000", ["http://[::1]:3000"]),
        ("https://xn--r8jz45g.xn--zckzah", ["https://xn--r8jz45g.xn--zckzah"]),
        ("http://pos_1:3000", ["http://pos_1:3000"]),
    ],
)
def test_origins_are_read_from_the_environment(monkeypatch, value, expected):
    assert _origins(monkeypatch, value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        " , ",
        "pos.example.com",
        "https://pos.example.com/",
        "https://pos.example.com/app",
        "https://pos.example.com?x=1",
        "https://pos.example.com:443",
        "http://pos.example.com:80",
        "https://pos.example.com:",
        "https://pos.example.com:port",
        "https://pos.example.com:08443",
        "https://例え.テスト",
        "https://pos%2Eexample.com",
        "http://127.1:3000",
        "http://192.168.001.010",
        "http://0x7f000001",
        "http://[0:0:0:0:0:0:0:1]:3000",
        "https://user@pos.example.com",
        "https://*.example.com",
        "https://a.example.com https://b.example.com",
        "https://pos.example.com,*",
        "null",
        "ftp://pos.example.com",
        '["https://pos.example.com"]',
    ],
)
def test_a_value_no_browser_would_match_is_refused(monkeypatch, value):
    with pytest.raises(ValidationError, match="CORS_ALLOW_ORIGINS"):
        _origins(monkeypatch, value)


def test_only_a_named_origin_may_read_the_answer(monkeypatch):
    app = FastAPI()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_origins(monkeypatch, "https://pos.example.com"),
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.get("/")(lambda: {})
    client = TestClient(app)
    preflight = {"Access-Control-Request-Method": "POST"}

    named = {"Origin": "https://pos.example.com"}
    assert client.get("/", headers=named).headers["access-control-allow-origin"] == named["Origin"]
    assert client.options("/", headers=named | preflight).status_code == 200

    other = {"Origin": "https://other.example.com"}
    assert "access-control-allow-origin" not in client.get("/", headers=other).headers
    assert client.options("/", headers=other | preflight).status_code == 400
    # A native client sends no Origin and is answered as before
    assert client.get("/").status_code == 200
