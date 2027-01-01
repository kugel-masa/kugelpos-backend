# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
"""
TranlogDeliveryStatus repository module

This module provides repository classes for managing transaction log delivery statuses.
It handles storing, retrieving, and updating the delivery status of transaction logs.
"""
from logging import getLogger
from pymongo.asynchronous.database import AsyncDatabase
from typing import Optional, List
from datetime import datetime, timedelta, timezone

from kugel_common.utils.misc import get_app_time
from kugel_common.models.repositories.abstract_repository import AbstractRepository
from kugel_common.models.documents.terminal_info_document import TerminalInfoDocument
from app.models.documents.tranlog_delivery_status_document import NOT_HANDED_TO_BROKER_STATUSES, TranlogDeliveryStatus
from app.config.settings import settings

logger = getLogger(__name__)


class TranlogDeliveryStatusRepository(AbstractRepository[TranlogDeliveryStatus]):
    """
    Transaction Log Delivery Status Repository

    A repository for managing transaction log delivery statuses,
    extending AbstractRepository and providing specific implementation
    for MongoDB operations related to transaction log delivery tracking.
    """

    def __init__(self, db: AsyncDatabase, terminal_info: TerminalInfoDocument):
        """
        Initialize the repository

        Args:
            db: MongoDB database connection instance
        """
        super().__init__(settings.DB_COLLECTION_NAME_TRAN_LOG_DELIVERY_STATUS, TranlogDeliveryStatus, db)
        self.terminal_info = terminal_info

    async def create_status_async(
        self, event_id: str, transaction_no: int, payload: dict, services: List[dict] = None
    ) -> bool:
        """
        Create a new delivery status document

        Args:
            event_id: Event ID (UUID)
            transaction_no: Transaction number
            payload: Message payload
            services: List of service dictionaries

        Returns:
            bool: True if creation was successful, False otherwise

        Raises:
            DuplicateKeyException: If a document with the same key already exists
            RepositoryException: If any other database error occurs
        """
        now = get_app_time()
        tenant_id = self.terminal_info.tenant_id
        store_code = self.terminal_info.store_code
        terminal_no = self.terminal_info.terminal_no
        business_date = self.terminal_info.business_date
        open_counter = self.terminal_info.open_counter

        # Process service information
        service_status_list = []
        if services:
            for service in services:
                service_status = TranlogDeliveryStatus.ServiceStatus(
                    service_name=service.get("service_name"), status=service.get("status", "pending")
                )
                service_status_list.append(service_status)

        # Create document
        tranlog_delivery_status = TranlogDeliveryStatus(
            event_id=event_id,
            published_at=now,
            tenant_id=tenant_id,
            store_code=store_code,
            terminal_no=terminal_no,
            transaction_no=transaction_no,
            business_date=business_date,
            open_counter=open_counter,
            payload=payload,
            services=service_status_list,
            # Not handed to the broker yet (issue #230). This document is created in
            # the transaction that stores the tranlog, and the publish comes after the
            # commit. Written as "published", a tranlog never published because the
            # process stopped in between would not be republished.
            status="pending",
            last_updated_at=now,
        )

        # Save to database
        return await self.create_async(tranlog_delivery_status)

    @staticmethod
    def _event_filter(event_id: str, tenant_id: Optional[str]) -> dict:
        """
        Filter for one event's document, held to a tenant when one is given

        The collection is shared by all tenants (issue #391). A consumer's
        acknowledgement names the tenant it was authenticated for, and only that
        tenant's document may match. The publisher and the republish job leave
        the tenant out: they work from documents they have already read.
        """
        if tenant_id is None:
            return {"event_id": event_id}
        return {"event_id": event_id, "tenant_id": tenant_id}

    async def find_by_event_id(self, event_id: str, tenant_id: Optional[str] = None) -> Optional[TranlogDeliveryStatus]:
        """
        Find delivery status by event ID

        Args:
            event_id: Event ID to search for
            tenant_id: When given, only that tenant's document matches (issue #391)

        Returns:
            TranlogDeliveryStatus: Matching document if found, None otherwise
        """
        return await self.get_one_async(self._event_filter(event_id, tenant_id))

    async def find_by_transaction_info(
        self, tenant_id: str, store_code: str, terminal_no: int, transaction_no: int
    ) -> List[TranlogDeliveryStatus]:
        """
        Find delivery statuses by transaction information

        Args:
            tenant_id: Tenant ID
            store_code: Store code
            terminal_no: Terminal number
            transaction_no: Transaction number

        Returns:
            List[TranlogDeliveryStatus]: List of matching delivery status documents
        """
        filter_dict = {
            "tenant_id": tenant_id,
            "store_code": store_code,
            "terminal_no": terminal_no,
            "transaction_no": transaction_no,
        }
        return await self.get_list_async(filter_dict)

    async def find_by_business_date(
        self, tenant_id: str, store_code: str, business_date: str
    ) -> List[TranlogDeliveryStatus]:
        """
        Find delivery statuses by business date

        Args:
            tenant_id: Tenant ID
            store_code: Store code
            business_date: Business date (YYYYMMDD format)

        Returns:
            List[TranlogDeliveryStatus]: List of matching delivery status documents
        """
        filter_dict = {"tenant_id": tenant_id, "store_code": store_code, "business_date": business_date}
        return await self.get_list_async(filter_dict)

    async def find_pending_deliveries(self, hours_ago: int = 24) -> List[TranlogDeliveryStatus]:
        """
        Find pending delivery statuses

        Searches for messages that were published within the specified time frame
        and haven't been completely delivered yet.

        Args:
            hours_ago: How many hours back to search (default: 24 hours)

        Returns:
            List[TranlogDeliveryStatus]: List of pending delivery status documents
        """
        time_threshold = get_app_time() - timedelta(hours=hours_ago)
        filter_dict = {
            "published_at": {"$gte": time_threshold},
            # not in delivered status
            "status": {"$nin": ["delivered"]},
        }
        return await self.get_list_async(filter_dict)

    async def update_service_status(
        self,
        event_id: str,
        service_name: str,
        status: str,
        update_time: datetime = None,
        message: str = None,
        *,
        tenant_id: str,
    ) -> bool:
        """
        Update the status of a specific service

        Updates the status of a specific service for a given event. The document
        must belong to ``tenant_id``: a consumer acknowledges only for the tenant
        its token was issued for (issue #391).

        Args:
            event_id: Target event ID
            service_name: Target service name
            status: New status (pending/delivered/failed)
            update_time: Update timestamp (current time if None)
            message: Additional message
            tenant_id: Tenant the document must belong to

        Returns:
            bool: True if update was successful, False otherwise
        """
        if update_time is None:
            update_time = get_app_time()

        # Update service status
        update_dict = {
            "$set": {
                "services.$[elem].status": status,
                "services.$[elem].update_time": update_time,
                "last_updated_at": get_app_time(),
            }
        }

        if message is not None:
            update_dict["$set"]["services.$[elem].message"] = message

        array_filters = [{"elem.service_name": service_name}]

        if self.dbcollection is None:
            await self.initialize()

        try:
            result = await self.dbcollection.update_one(
                self._event_filter(event_id, tenant_id),
                update_dict,
                array_filters=array_filters,
                session=self.session,
            )

            # Check all service statuses to update overall status
            if result.modified_count > 0:
                doc = await self.find_by_event_id(event_id, tenant_id=tenant_id)
                if doc:
                    all_delivered = all(service.status == "delivered" for service in doc.services)
                    any_failed = any(service.status == "failed" for service in doc.services)
                    any_pending = any(service.status == "pending" for service in doc.services)

                    if any_failed:
                        await self.update_delivery_status(event_id, "partially_delivered", tenant_id=tenant_id)
                    elif all_delivered:
                        await self.update_delivery_status(event_id, "delivered", tenant_id=tenant_id)
                    elif any_pending:
                        await self.update_delivery_status(event_id, "published", tenant_id=tenant_id)

            return result.modified_count > 0
        except Exception as e:
            logger.error(f"Failed to update service status: {e}")
            return False

    async def claim_warning(self, event_id: str) -> bool:
        """
        Take on the undelivered warning for this tranlog (issue #230)

        The warning is sent once per tranlog. Without a record it went out on every
        republish run, up to 288 times per tranlog over the 24-hour window. The job
        runs in every uvicorn worker, so the record is a conditional update that
        only one worker can make, made before the warning is sent: a worker that
        stops in between loses the warning, rather than every worker sending it.

        Args:
            event_id: Target event ID

        Returns:
            bool: True if this caller holds the warning and should send it
        """
        if self.dbcollection is None:
            await self.initialize()
        result = await self.dbcollection.update_one(
            {"event_id": event_id, "warning_sent_at": None},
            {"$set": {"warning_sent_at": get_app_time()}},
            session=self.session,
        )
        return result.modified_count == 1

    async def mark_handed_off(self, event_id: str) -> bool:
        """
        Record that the broker has taken this tranlog (issue #230)

        Sets the overall status to ``published`` and stamps ``handed_off_at``. The
        stamp is written here and nowhere else: ``update_delivery_status(...,
        "published")`` also runs when a consumer acknowledges, which is not a hand-off.

        Args:
            event_id: Target event ID

        Returns:
            bool: True if update was successful, False otherwise
        """
        now = get_app_time()
        return await self.update_one_async(
            {"event_id": event_id},
            {"status": "published", "handed_off_at": now, "last_updated_at": now},
            max_retries=10,
        )

    async def find_latest_received_published_at(
        self, service_name: str, since: datetime, received_before: datetime
    ) -> Optional[datetime]:
        """
        The newest ``published_at`` among the tranlogs ``service_name`` has acknowledged (issue #230)

        It stands for how far the consumer has read its queue. A tranlog handed to the
        broker before this point and still unacknowledged by the consumer was most
        likely skipped: the queue is read in order. The order is not strict (concurrent
        handlers, Dapr retries), but the 15-minute wait and the one-run margin make
        that rare, and a copy that arrives while the original is still being processed
        is dropped by event_id.

        ``published_at`` is when the document was created, never later than the
        hand-off, so the point is never overestimated. Acknowledgements newer than
        ``received_before`` are left out: a tranlog handed off just before them may
        still be in the consumer's hands.

        The acknowledgement time is read from ``update_time`` (what
        ``update_service_status`` writes) or ``received_at`` (the field the model
        declares), so that it keeps working whichever one is written.

        Args:
            service_name: Consumer to look at
            since: Start of the republish window
            received_before: Only acknowledgements at or before this time count

        Returns:
            Optional[datetime]: The newest ``published_at`` (UTC), or None if the
            consumer has acknowledged nothing in the window
        """
        if self.dbcollection is None:
            await self.initialize()
        doc = await self.dbcollection.find_one(
            {
                "published_at": {"$gte": since},
                "services": {
                    "$elemMatch": {
                        "service_name": service_name,
                        "status": "received",
                        "$or": [
                            {"update_time": {"$lte": received_before}},
                            {"received_at": {"$lte": received_before}},
                        ],
                    }
                },
            },
            projection={"published_at": 1},
            sort=[("published_at", -1)],
            session=self.session,
        )
        if doc is None:
            return None
        published_at: datetime = doc["published_at"]
        # MongoDB returns naive UTC.
        return published_at if published_at.tzinfo else published_at.replace(tzinfo=timezone.utc)

    async def claim_publish(self, event_id: str, until: datetime) -> bool:
        """
        Take on this run's republish of a tranlog the broker has not taken (issue #297)

        The job runs in every process, so only the one whose conditional update
        matches sends it. A tranlog handed to the broker since the caller read it no
        longer matches. The claim is never released: after a refused publish it
        expires at ``until``, and the next run sends the tranlog again.

        Args:
            event_id: Target event ID
            until: When the claim expires

        Returns:
            bool: True if this caller holds the claim
        """
        if self.dbcollection is None:
            await self.initialize()
        result = await self.dbcollection.update_one(
            {
                "event_id": event_id,
                "$and": [
                    # The same statuses as is_not_handed_to_broker
                    {
                        "$or": [
                            {"status": {"$in": list(NOT_HANDED_TO_BROKER_STATUSES)}},
                            {"status": "failed", "handed_off_at": None},
                        ]
                    },
                    {
                        "$or": [
                            {"publish_claim_expires_at": None},
                            {"publish_claim_expires_at": {"$lte": get_app_time()}},
                        ]
                    },
                ],
            },
            {"$set": {"publish_claim_expires_at": until}},
            session=self.session,
        )
        return result.modified_count == 1

    async def claim_republish(self, event_id: str, until: datetime) -> bool:
        """
        Take on the one-time republish of a skipped tranlog (issue #230)

        The job runs in every uvicorn worker, so only the worker whose conditional
        update matches sends it. A claim whose worker stopped before sending expires
        at ``until``, and the next run takes it over.

        Args:
            event_id: Target event ID
            until: When the claim expires

        Returns:
            bool: True if this caller holds the claim
        """
        if self.dbcollection is None:
            await self.initialize()
        result = await self.dbcollection.update_one(
            {
                "event_id": event_id,
                "republished_at": None,
                "$or": [
                    {"republish_claim_expires_at": None},
                    {"republish_claim_expires_at": {"$lte": get_app_time()}},
                ],
            },
            {"$set": {"republish_claim_expires_at": until}},
            session=self.session,
        )
        return result.modified_count == 1

    async def mark_republished(self, event_id: str) -> bool:
        """
        Record that the skipped tranlog has been sent again (issue #230). It is not sent a third time.

        Args:
            event_id: Target event ID

        Returns:
            bool: True if update was successful, False otherwise
        """
        return await self.update_one_async({"event_id": event_id}, {"republished_at": get_app_time()})

    async def update_delivery_status(self, event_id: str, status: str, tenant_id: Optional[str] = None) -> bool:
        """
        Update overall delivery status

        Args:
            event_id: Target event ID
            status: New status (pending/publish_failed/published/delivered/partially_delivered/failed)
            tenant_id: When given, only that tenant's document is updated (issue #391)

        Returns:
            bool: True if update was successful, False otherwise
        """
        update_dict = {"status": status, "last_updated_at": get_app_time()}
        return await self.update_one_async(self._event_filter(event_id, tenant_id), update_dict, max_retries=10)
