# Copyright 2026 masa@kugel
"""GetItemDetail returns the price with its decimals (issue #412)."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from kugel_common.grpc import item_service_pb2
from kugel_common.security import GrpcCaller

from app.grpc.item_service_impl import ItemServiceImpl
from app.models.documents.item_store_detail_document import ItemStoreDetailDocument

MODULE = "app.grpc.item_service_impl"


@pytest.mark.parametrize(
    "unit_price,store_price,exact,whole",
    [
        (12.34, None, 12.34, 12),
        (12.34, 9.99, 9.99, 9),
        (100.0, None, 100.0, 100),
        (0.0, None, 0.0, 0),
        (None, None, 0.0, 0),
    ],
)
@pytest.mark.asyncio
async def test_the_price_keeps_its_decimals(unit_price, store_price, exact, whole):
    item = ItemStoreDetailDocument(item_code="ITEM001", tax_code="01", unit_price=unit_price, store_price=store_price)
    master_service = MagicMock()
    master_service.get_item_store_detail_by_code_async = AsyncMock(return_value=item)
    request = item_service_pb2.ItemDetailRequest(tenant_id="T001", store_code="S001", item_code="ITEM001")

    with (
        patch(f"{MODULE}.get_grpc_caller", new_callable=AsyncMock, return_value=GrpcCaller("T001", "S001")),
        patch(f"{MODULE}.get_item_store_master_service_async", new_callable=AsyncMock, return_value=master_service),
    ):
        response = await ItemServiceImpl().GetItemDetail(request, MagicMock())

    # Over the wire, so what a client reads is what is compared
    received = item_service_pb2.ItemDetailResponse.FromString(response.SerializeToString())
    assert received.HasField("exact_price")
    assert received.exact_price == exact
    assert received.price == whole  # an older client still gets what it got
