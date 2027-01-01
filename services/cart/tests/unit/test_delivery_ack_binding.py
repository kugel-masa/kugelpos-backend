"""A delivery acknowledgement is bound to the tenant and service that send it (issue #391).

``POST .../transactions/{transaction_no}/delivery-status`` records that a consumer
has received a transaction log. Once every consumer reads ``received`` the log is
``delivered`` and is no longer republished, so an acknowledgement has to come from
the consumer it names, for the tenant of the log:

- the shared PUBSUB_NOTIFY_API_KEY names neither, and is refused (401);
- a token for another tenant than the path is refused (400), before the terminal is read;
- a body ``service`` other than the token's is refused (403);
- the update matches the tenant as well as the event_id, in a collection shared by all tenants.
"""

import copy
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from kugel_common.config.settings import settings as common_settings
from kugel_common.exceptions import register_exception_handlers
from kugel_common.utils.service_auth import create_service_token

from app.api.v1.tran import router as tran_router
from app.config.settings import settings
from app.exceptions.cart_error_codes import CartErrorCode

TENANT_A = "TA391"
TENANT_B = "TB391"
STORE = "S391"
TERMINAL_NO = 1
TRANSACTION_NO = 100
EVENT_A = "evt-391-a"
EVENT_B = "evt-391-b"
CONSUMERS = ("report", "journal", "stock")


class _FakeCollection:
    """The part of a MongoDB collection the delivery-status repository uses, on plain dicts."""

    def __init__(self, docs: Optional[list[dict]] = None):
        self.docs = docs or []

    @staticmethod
    def _matches(doc: dict, filter: dict) -> bool:
        for key, value in filter.items():
            if key.startswith("$") or isinstance(value, dict):
                raise AssertionError(f"filter not supported by the fake: {filter}")
            if doc.get(key) != value:
                return False
        return True

    async def find_one(self, filter: dict, *args: Any, **kwargs: Any) -> Optional[dict]:
        found = next((doc for doc in self.docs if self._matches(doc, filter)), None)
        return copy.deepcopy(found)

    async def update_one(
        self, filter: dict, update: dict, array_filters: Optional[list] = None, session: Any = None, **kwargs: Any
    ) -> SimpleNamespace:
        doc = next((doc for doc in self.docs if self._matches(doc, filter)), None)
        if doc is None:
            return SimpleNamespace(modified_count=0, matched_count=0)
        for path, value in update.get("$set", {}).items():
            if path.startswith("services.$[elem]."):
                field = path.split(".", 2)[2]
                wanted = (array_filters or [{}])[0].get("elem.service_name")
                for service in doc["services"]:
                    if service["service_name"] == wanted:
                        service[field] = value
            else:
                doc[path] = value
        return SimpleNamespace(modified_count=1, matched_count=1)


class _FakeDb:
    def __init__(self, collections: dict[str, _FakeCollection]):
        self.collections = collections

    def get_collection(self, name: str) -> _FakeCollection:
        return self.collections.setdefault(name, _FakeCollection())


def _delivery_doc(tenant_id: str, event_id: str) -> dict:
    return {
        "event_id": event_id,
        "published_at": datetime(2026, 12, 31, 3, 0),
        "tenant_id": tenant_id,
        "store_code": STORE,
        "terminal_no": TERMINAL_NO,
        "transaction_no": TRANSACTION_NO,
        "business_date": "20261231",
        "open_counter": 1,
        "payload": {"event_id": event_id},
        "services": [{"service_name": name, "status": "pending"} for name in CONSUMERS],
        "status": "published",
    }


def _terminal(tenant_id: str) -> dict:
    return {
        "tenant_id": tenant_id,
        "store_code": STORE,
        "terminal_no": TERMINAL_NO,
        "terminal_id": f"{tenant_id}-{STORE}-{TERMINAL_NO}",
        "description": "terminal",
        "function_mode": "Sales",
        "status": "Opened",
        "business_date": "20261231",
        "open_counter": 1,
        "business_counter": 1,
        "api_key": "terminal-api-key",
    }


class _Stack:
    """The endpoint with the terminal service and MongoDB replaced by fakes."""

    def __init__(self):
        self.shared = _FakeCollection([_delivery_doc(TENANT_A, EVENT_A), _delivery_doc(TENANT_B, EVENT_B)])
        self.commons_db = _FakeDb({settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS: self.shared})
        self.terminal_client = MagicMock()
        self.terminal_client.get = AsyncMock(side_effect=self._terminal_response)
        self.app = FastAPI()
        self.app.include_router(tran_router, prefix="/api/v1")
        register_exception_handlers(self.app)
        self.app.state.master_cache_backend = MagicMock()

    async def _terminal_response(self, endpoint: str, headers: Optional[dict] = None, **kwargs: Any) -> dict:
        tenant_id = endpoint.rsplit("/", 1)[1].split("-")[0]
        return {"data": _terminal(tenant_id)}

    async def _get_db(self, name: str) -> _FakeDb:
        if name == f"{settings.DB_NAME_PREFIX}_commons":
            return self.commons_db
        return _FakeDb({})

    def doc(self, event_id: str) -> dict:
        return next(doc for doc in self.shared.docs if doc["event_id"] == event_id)

    async def post(
        self,
        *,
        path_tenant: str = TENANT_A,
        event_id: str = EVENT_A,
        service: str = "journal",
        headers: Optional[dict] = None,
    ):
        url = (
            f"/api/v1/tenants/{path_tenant}/stores/{STORE}/terminals/{TERMINAL_NO}"
            f"/transactions/{TRANSACTION_NO}/delivery-status"
        )
        body = {"event_id": event_id, "service": service, "status": "received"}
        with (
            patch(
                "kugel_common.utils.http_client_helper.get_pooled_client",
                new_callable=AsyncMock,
                return_value=self.terminal_client,
            ),
            patch("app.api.v1.tran.db_helper.get_db_async", side_effect=self._get_db),
        ):
            transport = ASGITransport(app=self.app, raise_app_exceptions=False)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post(url, json=body, headers=headers or {})


def _bearer(tenant_id: str, service: str) -> dict:
    return {"Authorization": f"Bearer {create_service_token(tenant_id=tenant_id, service_name=service)}"}


@pytest.fixture
def stack() -> _Stack:
    return _Stack()


@pytest.mark.asyncio
async def test_the_shared_key_alone_is_refused(stack):
    before = copy.deepcopy(stack.shared.docs)

    resp = await stack.post(headers={"X-API-Key": common_settings.PUBSUB_NOTIFY_API_KEY})

    assert resp.status_code == 401, resp.text
    assert stack.shared.docs == before
    stack.terminal_client.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_the_shared_key_next_to_a_terminal_token_is_refused(stack):
    """A token that is not a service token does not let the shared key through either."""
    before = copy.deepcopy(stack.shared.docs)

    resp = await stack.post(
        headers={"X-API-Key": common_settings.PUBSUB_NOTIFY_API_KEY, "Authorization": "Bearer not-a-service-token"}
    )

    assert resp.status_code == 401, resp.text
    assert stack.shared.docs == before
    stack.terminal_client.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_token_for_another_tenant_than_the_path_is_refused_before_the_terminal_is_read(stack):
    before = copy.deepcopy(stack.shared.docs)

    resp = await stack.post(path_tenant=TENANT_A, headers=_bearer(TENANT_B, "journal"))

    assert resp.status_code == 400, resp.text
    assert resp.json()["userError"]["code"] == CartErrorCode.DELIVERY_ACK_TENANT_MISMATCH == "404005", resp.text
    assert stack.shared.docs == before
    stack.terminal_client.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_body_service_other_than_the_token_is_refused(stack):
    before = copy.deepcopy(stack.shared.docs)

    resp = await stack.post(service="report", headers=_bearer(TENANT_A, "journal"))

    assert resp.status_code == 403, resp.text
    assert resp.json()["userError"]["code"] == CartErrorCode.DELIVERY_ACK_SERVICE_MISMATCH == "404006", resp.text
    assert stack.shared.docs == before
    stack.terminal_client.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_token_for_tenant_a_cannot_update_a_document_of_tenant_b_by_its_event_id(stack):
    before = copy.deepcopy(stack.shared.docs)

    resp = await stack.post(path_tenant=TENANT_A, event_id=EVENT_B, headers=_bearer(TENANT_A, "journal"))

    assert resp.status_code != 200, resp.text
    assert stack.shared.docs == before


@pytest.mark.asyncio
async def test_report_journal_and_stock_acknowledge_and_the_log_becomes_delivered(stack):
    for consumer in CONSUMERS:
        # What each consumer sends: a service token for the log's tenant, its own
        # name in both the token and the body.
        resp = await stack.post(service=consumer, headers=_bearer(TENANT_A, consumer))
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["service"] == consumer

    doc = stack.doc(EVENT_A)
    assert [s["status"] for s in doc["services"]] == ["received"] * len(CONSUMERS)
    assert doc["status"] == "delivered"
    # The other tenant's log is untouched.
    assert stack.doc(EVENT_B) == _delivery_doc(TENANT_B, EVENT_B)


@pytest.mark.asyncio
async def test_one_consumer_cannot_acknowledge_for_the_others(stack):
    """journal alone cannot turn the log into delivered by naming report and stock."""
    for named in CONSUMERS:
        await stack.post(service=named, headers=_bearer(TENANT_A, "journal"))

    doc = stack.doc(EVENT_A)
    assert {s["service_name"]: s["status"] for s in doc["services"]} == {
        "report": "pending",
        "journal": "received",
        "stock": "pending",
    }
    assert doc["status"] != "delivered"


def test_the_openapi_security_of_the_endpoint_is_the_bearer_token_alone():
    app = FastAPI()
    app.include_router(tran_router, prefix="/api/v1")
    path = (
        "/api/v1/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}"
        "/transactions/{transaction_no}/delivery-status"
    )

    security = app.openapi()["paths"][path]["post"]["security"]

    assert security == [{"OAuth2PasswordBearer": []}]
