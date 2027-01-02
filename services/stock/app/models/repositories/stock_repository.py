# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from typing import Optional, List
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError
from kugel_common.models.repositories.abstract_repository import AbstractRepository
from kugel_common.utils.misc import get_app_time
from app.models.documents.stock_document import StockDocument
from app.models.repositories.natural_key_id import natural_key_id
from app.config.settings import settings


class StockRepository(AbstractRepository[StockDocument]):
    def __init__(self, database: AsyncDatabase):
        super().__init__(settings.DB_COLLECTION_NAME_STOCK, StockDocument, database)

    async def find_by_item_async(self, tenant_id: str, store_code: str, item_code: str) -> Optional[StockDocument]:
        """Find stock by tenant, store and item code"""
        return await self.get_one_async({"tenant_id": tenant_id, "store_code": store_code, "item_code": item_code})

    async def find_by_store_async(
        self, tenant_id: str, store_code: str, skip: int = 0, limit: int = 100
    ) -> List[StockDocument]:
        """Find all stocks for a store"""
        if self.dbcollection is None:
            await self.initialize()

        cursor = (
            self.dbcollection.find({"tenant_id": tenant_id, "store_code": store_code})
            .sort("item_code", 1)
            .skip(skip)
            .limit(limit)
        )

        documents = await cursor.to_list(length=limit if limit > 0 else None)
        return [StockDocument(**doc) for doc in documents]

    async def find_low_stock_async(self, tenant_id: str, store_code: str) -> List[StockDocument]:
        """Find items with stock below minimum quantity"""
        if self.dbcollection is None:
            await self.initialize()

        cursor = self.dbcollection.find(
            {
                "tenant_id": tenant_id,
                "store_code": store_code,
                "$expr": {"$lt": ["$current_quantity", "$minimum_quantity"]},
            }
        )
        documents = await cursor.to_list(length=None)
        return [StockDocument(**doc) for doc in documents]

    async def update_quantity_async(
        self, tenant_id: str, store_code: str, item_code: str, new_quantity: float, transaction_id: Optional[str] = None
    ) -> bool:
        """Update stock quantity"""
        update_data = {"current_quantity": new_quantity, "last_transaction_id": transaction_id}
        return await self.update_one_async(
            {"tenant_id": tenant_id, "store_code": store_code, "item_code": item_code}, update_data
        )

    async def update_quantity_atomic_async(
        self,
        tenant_id: str,
        store_code: str,
        item_code: str,
        quantity_change: float,
        transaction_id: Optional[str] = None,
    ) -> Optional[StockDocument]:
        """Atomically update stock quantity using findAndModify to prevent race conditions.

        The row is created with an ``_id`` derived from its natural key, so
        concurrent first movements of an item cannot create two rows while the
        unique index does not exist (issue #413).
        """
        now = get_app_time()
        key = {"tenant_id": tenant_id, "store_code": store_code, "item_code": item_code}
        return await self._upsert_by_key_async(
            key,
            {
                "$inc": {"current_quantity": quantity_change},
                "$set": {"last_transaction_id": transaction_id, "updated_at": now},
                "$setOnInsert": {
                    **key,
                    "minimum_quantity": 0.0,
                    "reorder_point": 0.0,
                    "reorder_quantity": 0.0,
                    "created_at": now,
                },
            },
        )

    async def set_levels_async(
        self, tenant_id: str, store_code: str, item_code: str, levels: dict[str, float]
    ) -> Optional[StockDocument]:
        """Set an item's stock levels (minimum, reorder), creating its row at quantity 0 if there is none."""
        now = get_app_time()
        key = {"tenant_id": tenant_id, "store_code": store_code, "item_code": item_code}
        defaults = {"current_quantity": 0.0, "minimum_quantity": 0.0, "reorder_point": 0.0, "reorder_quantity": 0.0}
        return await self._upsert_by_key_async(
            key,
            {
                "$set": {**levels, "updated_at": now},
                "$setOnInsert": {
                    **key,
                    **{name: value for name, value in defaults.items() if name not in levels},
                    "created_at": now,
                },
            },
        )

    async def _upsert_by_key_async(self, key: dict, update: dict) -> Optional[StockDocument]:
        """
        Update the row of ``key``, or create it under the ``_id`` derived from ``key``.

        The lookup stays on the natural key, so a row stored with a generated
        ObjectId is still found.
        """
        if self.dbcollection is None:
            await self.initialize()
        update = {**update, "$setOnInsert": {**update["$setOnInsert"], "_id": natural_key_id(key)}}

        async def upsert():
            return await self.dbcollection.find_one_and_update(
                filter=key, update=update, upsert=True, return_document=True
            )

        try:
            result = await upsert()
        except DuplicateKeyError:
            # A concurrent call created the row first. Nothing of this update
            # was applied, and now the row is found.
            result = await upsert()

        if result:
            return StockDocument(**result)
        return None

    async def count_by_store_async(self, tenant_id: str, store_code: str) -> int:
        """Count all stocks for a store"""
        if self.dbcollection is None:
            await self.initialize()

        return await self.dbcollection.count_documents({"tenant_id": tenant_id, "store_code": store_code})

    async def find_reorder_alerts_async(self, tenant_id: str, store_code: str) -> List[StockDocument]:
        """Find items with stock below reorder point"""
        if self.dbcollection is None:
            await self.initialize()

        cursor = self.dbcollection.find(
            {
                "tenant_id": tenant_id,
                "store_code": store_code,
                "$expr": {
                    "$and": [
                        {"$gt": ["$reorder_point", 0]},  # Only check if reorder point is set
                        {"$lte": ["$current_quantity", "$reorder_point"]},
                    ]
                },
            }
        )
        documents = await cursor.to_list(length=None)
        return [StockDocument(**doc) for doc in documents]

    async def update_reorder_parameters_async(
        self, tenant_id: str, store_code: str, item_code: str, reorder_point: float, reorder_quantity: float
    ) -> bool:
        """Update reorder point and quantity for an item"""
        update_data = {"reorder_point": reorder_point, "reorder_quantity": reorder_quantity}
        return await self.update_one_async(
            {"tenant_id": tenant_id, "store_code": store_code, "item_code": item_code}, update_data
        )
