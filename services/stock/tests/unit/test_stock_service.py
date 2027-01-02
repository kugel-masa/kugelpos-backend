# Copyright 2025 masa@kugel
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
import pytest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.stock_service import StockService
from app.models.documents import StockDocument, StockUpdateDocument
from app.enums.update_type import UpdateType
from app.exceptions.stock_exceptions import StockNotFoundError


def make_stock(
    tenant_id="T001",
    store_code="S001",
    item_code="ITEM-01",
    current_quantity=100.0,
    minimum_quantity=10.0,
    reorder_point=20.0,
    reorder_quantity=50.0,
):
    return StockDocument(
        tenant_id=tenant_id,
        store_code=store_code,
        item_code=item_code,
        current_quantity=current_quantity,
        minimum_quantity=minimum_quantity,
        reorder_point=reorder_point,
        reorder_quantity=reorder_quantity,
    )


def make_update_record(**kwargs):
    defaults = dict(
        tenant_id="T001",
        store_code="S001",
        item_code="ITEM-01",
        update_type=UpdateType.SALE,
        quantity_change=-1.0,
        before_quantity=100.0,
        after_quantity=99.0,
        timestamp=datetime.now(timezone.utc),
    )
    defaults.update(kwargs)
    return StockUpdateDocument(**defaults)


def make_service():
    """Create a StockService with all repositories mocked."""
    mock_db = MagicMock()
    with patch("app.services.stock_service.StockRepository") as MockStockRepo, \
         patch("app.services.stock_service.StockUpdateRepository") as MockUpdateRepo:
        stock_repo = AsyncMock()
        update_repo = AsyncMock()
        # Default the idempotency pre-check to "not yet processed" so
        # existing tests don't have to set this up explicitly.
        update_repo.find_by_transaction_async = AsyncMock(return_value=[])
        MockStockRepo.return_value = stock_repo
        MockUpdateRepo.return_value = update_repo
        service = StockService(database=mock_db)
        # Replace after creation to control behavior
        service._stock_repository = stock_repo
        service._stock_update_repository = update_repo
    return service, stock_repo, update_repo


# ---------------------------------------------------------------------------
# get_stock_async
# ---------------------------------------------------------------------------

class TestGetStock:
    @pytest.mark.asyncio
    async def test_get_stock_returns_doc(self):
        svc, stock_repo, _ = make_service()
        stock = make_stock()
        stock_repo.find_by_item_async.return_value = stock

        result = await svc.get_stock_async("T001", "S001", "ITEM-01")

        assert result == stock

    @pytest.mark.asyncio
    async def test_get_stock_returns_none_when_not_found(self):
        svc, stock_repo, _ = make_service()
        stock_repo.find_by_item_async.return_value = None

        result = await svc.get_stock_async("T001", "S001", "NONEXISTENT")

        assert result is None


# ---------------------------------------------------------------------------
# get_store_stocks_async / get_low_stocks_async / get_reorder_alerts_async
# ---------------------------------------------------------------------------

class TestGetStockLists:
    @pytest.mark.asyncio
    async def test_get_store_stocks(self):
        svc, stock_repo, _ = make_service()
        stocks = [make_stock(), make_stock(item_code="ITEM-02")]
        stock_repo.find_by_store_async.return_value = stocks
        stock_repo.count_by_store_async.return_value = 2

        result, total = await svc.get_store_stocks_async("T001", "S001")

        assert len(result) == 2
        assert total == 2

    @pytest.mark.asyncio
    async def test_get_low_stocks(self):
        svc, stock_repo, _ = make_service()
        low_stocks = [make_stock(current_quantity=5.0, minimum_quantity=10.0)]
        stock_repo.find_low_stock_async.return_value = low_stocks

        result, count = await svc.get_low_stocks_async("T001", "S001")

        assert len(result) == 1
        assert count == 1

    @pytest.mark.asyncio
    async def test_get_reorder_alerts(self):
        svc, stock_repo, _ = make_service()
        alerts = [make_stock(current_quantity=15.0, reorder_point=20.0)]
        stock_repo.find_reorder_alerts_async.return_value = alerts

        result, count = await svc.get_reorder_alerts_async("T001", "S001")

        assert len(result) == 1
        assert count == 1


# ---------------------------------------------------------------------------
# update_stock_async
# ---------------------------------------------------------------------------

class TestUpdateStock:
    @pytest.mark.asyncio
    async def test_update_stock_success(self):
        svc, stock_repo, update_repo = make_service()
        updated_stock = make_stock(current_quantity=99.0)
        stock_repo.update_quantity_atomic_async.return_value = updated_stock
        update_repo.create_async.return_value = None

        result = await svc.update_stock_async(
            "T001", "S001", "ITEM-01",
            quantity_change=-1.0,
            update_type=UpdateType.SALE,
        )

        assert result.quantity_change == -1.0
        assert result.after_quantity == 99.0
        assert result.before_quantity == 100.0  # 99 - (-1) = 100

    @pytest.mark.asyncio
    async def test_update_stock_atomic_failure_raises(self):
        svc, stock_repo, _ = make_service()
        stock_repo.update_quantity_atomic_async.return_value = None

        with pytest.raises(StockNotFoundError):
            await svc.update_stock_async(
                "T001", "S001", "NONEXISTENT",
                quantity_change=-1.0,
                update_type=UpdateType.SALE,
            )

    @pytest.mark.asyncio
    async def test_update_stock_negative_logs_warning(self):
        """Stock going negative is allowed but logged as warning."""
        svc, stock_repo, update_repo = make_service()
        # Stock goes to -5 (backorder allowed)
        updated_stock = make_stock(current_quantity=-5.0)
        stock_repo.update_quantity_atomic_async.return_value = updated_stock
        update_repo.create_async.return_value = None

        result = await svc.update_stock_async(
            "T001", "S001", "ITEM-01",
            quantity_change=-105.0,
            update_type=UpdateType.SALE,
        )

        assert result.after_quantity == -5.0

    @pytest.mark.asyncio
    async def test_update_stock_triggers_alert_when_service_configured(self):
        """If alert_service is set, check_and_send_alerts is called."""
        mock_db = MagicMock()
        mock_alert = AsyncMock()
        with patch("app.services.stock_service.StockRepository") as MockStockRepo, \
             patch("app.services.stock_service.StockUpdateRepository") as MockUpdateRepo:
            stock_repo = AsyncMock()
            update_repo = AsyncMock()
            MockStockRepo.return_value = stock_repo
            MockUpdateRepo.return_value = update_repo
            svc = StockService(database=mock_db, alert_service=mock_alert)
            svc._stock_repository = stock_repo
            svc._stock_update_repository = update_repo

        updated_stock = make_stock(current_quantity=5.0)
        stock_repo.update_quantity_atomic_async.return_value = updated_stock
        update_repo.create_async.return_value = None

        await svc.update_stock_async(
            "T001", "S001", "ITEM-01",
            quantity_change=-1.0,
            update_type=UpdateType.SALE,
        )

        mock_alert.check_and_send_alerts.assert_called_once_with(updated_stock)


# ---------------------------------------------------------------------------
# get_stock_history_async
# ---------------------------------------------------------------------------

class TestGetStockHistory:
    @pytest.mark.asyncio
    async def test_get_stock_history(self):
        svc, _, update_repo = make_service()
        updates = [make_update_record(), make_update_record()]
        update_repo.find_by_item_async.return_value = updates
        update_repo.count_by_item_async.return_value = 2

        result, total = await svc.get_stock_history_async("T001", "S001", "ITEM-01")

        assert len(result) == 2
        assert total == 2


# ---------------------------------------------------------------------------
# set_minimum_quantity_async
# ---------------------------------------------------------------------------

class TestSetMinimumQuantity:
    @pytest.mark.asyncio
    async def test_set_minimum_quantity_creates_new_stock(self):
        """When stock doesn't exist, creates a new record."""
        svc, stock_repo, _ = make_service()
        stock_repo.find_by_item_async.return_value = None
        stock_repo.set_levels_async.return_value = make_stock()

        result = await svc.set_minimum_quantity_async("T001", "S001", "NEW-ITEM", 15.0)

        assert result is True
        stock_repo.set_levels_async.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_set_minimum_quantity_updates_existing(self):
        """When stock exists, updates minimum_quantity."""
        svc, stock_repo, _ = make_service()
        stock_repo.find_by_item_async.return_value = make_stock()
        stock_repo.update_one_async.return_value = True

        result = await svc.set_minimum_quantity_async("T001", "S001", "ITEM-01", 20.0)

        assert result is True
        stock_repo.update_one_async.assert_called_once()


# ---------------------------------------------------------------------------
# set_reorder_parameters_async
# ---------------------------------------------------------------------------

class TestSetReorderParameters:
    @pytest.mark.asyncio
    async def test_set_reorder_creates_new_stock(self):
        """When stock doesn't exist, creates a new record."""
        svc, stock_repo, _ = make_service()
        stock_repo.find_by_item_async.return_value = None
        stock_repo.set_levels_async.return_value = make_stock()

        result = await svc.set_reorder_parameters_async("T001", "S001", "NEW-ITEM", 25.0, 50.0)

        assert result is True
        stock_repo.set_levels_async.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_set_reorder_updates_existing(self):
        """When stock exists, updates reorder parameters."""
        svc, stock_repo, _ = make_service()
        stock_repo.find_by_item_async.return_value = make_stock()
        stock_repo.update_reorder_parameters_async.return_value = True

        result = await svc.set_reorder_parameters_async("T001", "S001", "ITEM-01", 25.0, 50.0)

        assert result is True

    @pytest.mark.asyncio
    async def test_set_reorder_triggers_alert_when_configured(self):
        """Alert is checked when updating existing stock with alert service."""
        mock_db = MagicMock()
        mock_alert = AsyncMock()
        with patch("app.services.stock_service.StockRepository") as MockStockRepo, \
             patch("app.services.stock_service.StockUpdateRepository") as MockUpdateRepo:
            stock_repo = AsyncMock()
            update_repo = AsyncMock()
            MockStockRepo.return_value = stock_repo
            MockUpdateRepo.return_value = update_repo
            svc = StockService(database=mock_db, alert_service=mock_alert)
            svc._stock_repository = stock_repo
            svc._stock_update_repository = update_repo

        existing_stock = make_stock(current_quantity=15.0)
        updated_stock = make_stock(current_quantity=15.0, reorder_point=25.0)
        stock_repo.find_by_item_async.side_effect = [existing_stock, updated_stock]
        stock_repo.update_reorder_parameters_async.return_value = True

        await svc.set_reorder_parameters_async("T001", "S001", "ITEM-01", 25.0, 50.0)

        mock_alert.check_and_send_alerts.assert_called_once_with(updated_stock)


# ---------------------------------------------------------------------------
# process_transaction_async
# ---------------------------------------------------------------------------

class TestProcessTransaction:
    def _make_tran_data(self, transaction_type=101, is_cancelled=False, line_items=None):
        return {
            "tenant_id": "T001",
            "store_code": "S001",
            "terminal_no": 1,
            "transaction_no": 100,
            "transaction_type": transaction_type,
            "sales": {"is_cancelled": is_cancelled},
            "line_items": line_items or [
                {"item_code": "ITEM-01", "quantity": 2, "is_cancelled": False},
            ],
        }

    @pytest.mark.asyncio
    async def test_normal_sales_reduces_stock(self):
        """NormalSales(101) reduces stock (sign=-1)."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()

        await svc.process_transaction_async(self._make_tran_data(transaction_type=101))

        svc.update_stock_async.assert_called_once()
        call_kwargs = svc.update_stock_async.call_args[1]
        assert call_kwargs["quantity_change"] == -2  # 2 * -1

    @pytest.mark.asyncio
    async def test_void_sales_restores_stock(self):
        """VoidSales(201) restores stock (sign=+1)."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()

        await svc.process_transaction_async(self._make_tran_data(transaction_type=201))

        call_kwargs = svc.update_stock_async.call_args[1]
        assert call_kwargs["quantity_change"] == 2

    @pytest.mark.asyncio
    async def test_return_sales_restores_stock(self):
        """ReturnSales(102) restores stock (sign=+1)."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()

        await svc.process_transaction_async(self._make_tran_data(transaction_type=102))

        call_kwargs = svc.update_stock_async.call_args[1]
        assert call_kwargs["quantity_change"] == 2

    @pytest.mark.asyncio
    async def test_void_return_reduces_stock(self):
        """VoidReturn(202) reduces stock (sign=-1)."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()

        await svc.process_transaction_async(self._make_tran_data(transaction_type=202))

        call_kwargs = svc.update_stock_async.call_args[1]
        assert call_kwargs["quantity_change"] == -2

    @pytest.mark.asyncio
    async def test_cancelled_transaction_skipped(self):
        """Cancelled transaction does not update stock."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()

        await svc.process_transaction_async(self._make_tran_data(is_cancelled=True))

        svc.update_stock_async.assert_not_called()

    @pytest.mark.asyncio
    async def test_cancelled_line_item_skipped(self):
        """Cancelled line item in transaction is skipped."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()
        items = [
            {"item_code": "ITEM-01", "quantity": 2, "is_cancelled": True},
            {"item_code": "ITEM-02", "quantity": 3, "is_cancelled": False},
        ]

        await svc.process_transaction_async(self._make_tran_data(line_items=items))

        assert svc.update_stock_async.call_count == 1

    @pytest.mark.asyncio
    async def test_unknown_transaction_type_skipped(self):
        """Unknown transaction type does not update stock."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()

        await svc.process_transaction_async(self._make_tran_data(transaction_type=999))

        svc.update_stock_async.assert_not_called()

    @pytest.mark.asyncio
    async def test_multiple_line_items_processed(self):
        """Multiple non-cancelled line items are all processed."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()
        items = [
            {"item_code": "ITEM-01", "quantity": 1, "is_cancelled": False},
            {"item_code": "ITEM-02", "quantity": 3, "is_cancelled": False},
        ]

        await svc.process_transaction_async(self._make_tran_data(line_items=items))

        assert svc.update_stock_async.call_count == 2

    @pytest.mark.asyncio
    async def test_process_transaction_exception_is_logged_and_reraised(self):
        """When update_stock_async raises, exception is caught, logged, and re-raised (lines 188-190)."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock(side_effect=RuntimeError("db failure"))

        with pytest.raises(RuntimeError, match="db failure"):
            await svc.process_transaction_async(self._make_tran_data(transaction_type=101))

    @staticmethod
    def _record(item_code, update_type="sale"):
        record = MagicMock()
        record.item_code = item_code
        record.update_type = update_type
        return record

    @pytest.mark.asyncio
    async def test_already_processed_transaction_is_skipped(self):
        """Issue #98: an item already recorded for this transaction is not
        applied again — re-applying $inc would double-decrement stock."""
        svc, _, update_repo = make_service()
        svc.update_stock_async = AsyncMock()
        update_repo.find_by_transaction_async = AsyncMock(return_value=[self._record("ITEM-01")])

        await svc.process_transaction_async(self._make_tran_data(transaction_type=101))

        update_repo.find_by_transaction_async.assert_awaited_once_with(
            tenant_id="T001", store_code="S001", terminal_no=1, transaction_no=100
        )
        svc.update_stock_async.assert_not_called()

    @pytest.mark.asyncio
    async def test_redelivery_applies_the_items_a_failed_delivery_did_not(self):
        """Issue #137: the first delivery applied ITEM-01 and then failed.
        The redelivery must apply ITEM-02 and ITEM-03, not skip the whole
        transaction because ITEM-01 is on record."""
        svc, _, update_repo = make_service()
        svc.update_stock_async = AsyncMock()
        update_repo.find_by_transaction_async = AsyncMock(return_value=[self._record("ITEM-01")])
        items = [
            {"item_code": "ITEM-01", "quantity": 1, "is_cancelled": False},
            {"item_code": "ITEM-02", "quantity": 2, "is_cancelled": False},
            {"item_code": "ITEM-03", "quantity": 3, "is_cancelled": False},
        ]

        await svc.process_transaction_async(self._make_tran_data(line_items=items))

        applied = {c.kwargs["item_code"]: c.kwargs["quantity_change"] for c in svc.update_stock_async.call_args_list}
        assert applied == {"ITEM-02": -2, "ITEM-03": -3}

    @pytest.mark.asyncio
    async def test_redelivery_by_cart_id_applies_the_remaining_items(self):
        """The same, on the client-carried path keyed on cart_id."""
        svc, _, update_repo = make_service()
        svc.update_stock_async = AsyncMock()
        update_repo.find_by_cart_id_async = AsyncMock(return_value=[self._record("ITEM-01")])
        data = self._make_tran_data(
            line_items=[
                {"item_code": "ITEM-01", "quantity": 1, "is_cancelled": False},
                {"item_code": "ITEM-02", "quantity": 2, "is_cancelled": False},
            ]
        )
        data["cart_id"] = "cart-001"

        await svc.process_transaction_async(data)

        update_repo.find_by_cart_id_async.assert_awaited_once_with(
            tenant_id="T001", store_code="S001", cart_id="cart-001"
        )
        assert [c.kwargs["item_code"] for c in svc.update_stock_async.call_args_list] == ["ITEM-02"]

    @pytest.mark.asyncio
    async def test_a_record_of_another_update_type_does_not_count(self):
        """A recorded movement of a different type is not this one."""
        svc, _, update_repo = make_service()
        svc.update_stock_async = AsyncMock()
        update_repo.find_by_transaction_async = AsyncMock(return_value=[self._record("ITEM-01", "void")])

        await svc.process_transaction_async(self._make_tran_data(transaction_type=101))

        svc.update_stock_async.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_the_same_item_on_two_lines_is_applied_once_with_both_quantities(self):
        """The cart adds a line per scan. Two lines of one item used to be two
        stock movements with the same (cart_id, item_code, update_type), so
        the unique index rejected the second and its quantity was lost."""
        svc, _, _ = make_service()
        svc.update_stock_async = AsyncMock()
        items = [
            {"item_code": "ITEM-01", "quantity": 1, "is_cancelled": False},
            {"item_code": "ITEM-02", "quantity": 1, "is_cancelled": False},
            {"item_code": "ITEM-01", "quantity": 2, "is_cancelled": False},
            {"item_code": "ITEM-01", "quantity": 5, "is_cancelled": True},
        ]

        await svc.process_transaction_async(self._make_tran_data(line_items=items))

        applied = {c.kwargs["item_code"]: c.kwargs["quantity_change"] for c in svc.update_stock_async.call_args_list}
        assert applied == {"ITEM-01": -3, "ITEM-02": -1}

    @pytest.mark.asyncio
    async def test_duplicate_at_db_layer_rolls_back_inc(self):
        """Issue #98: if the unique partial index catches a duplicate at
        the StockUpdateDocument insert (Dapr redelivered past the
        state-store check AND past the pre-check window), the prior $inc
        must be rolled back so stock stays balanced."""
        from kugel_common.exceptions import DuplicateKeyException
        from app.enums.update_type import UpdateType
        from app.models.documents import StockDocument

        svc, stock_repo, update_repo = make_service()
        # First $inc returns the new total
        post_inc_doc = MagicMock(spec=StockDocument)
        post_inc_doc.current_quantity = 8.0
        stock_repo.update_quantity_atomic_async = AsyncMock(
            side_effect=[post_inc_doc, post_inc_doc]  # initial $inc, then rollback $inc
        )
        # The StockUpdateDocument insert hits the unique index
        update_repo.create_async = AsyncMock(
            side_effect=DuplicateKeyException(
                message="duplicate", collection_name="stock_updates", key={"transaction_no": 100}
            )
        )
        existing_record = MagicMock()
        update_repo.get_one_async = AsyncMock(return_value=existing_record)

        result = await svc.update_stock_async(
            tenant_id="T001",
            store_code="S001",
            item_code="ITEM-01",
            quantity_change=-2.0,
            update_type=UpdateType.SALE,
            terminal_no=1,
            transaction_no=100,
        )

        # $inc must have been called twice: once forward, once to roll back
        assert stock_repo.update_quantity_atomic_async.await_count == 2
        # Second call uses the OPPOSITE quantity_change to compensate
        rollback_call = stock_repo.update_quantity_atomic_async.await_args_list[1]
        assert rollback_call[0][3] == 2.0  # +quantity_change (compensating -2.0)
        # The existing record (from the first delivery) is returned
        assert result is existing_record


# ---------------------------------------------------------------------------
# set_reorder_parameters_async - new stock with alert_service (line 239)
# ---------------------------------------------------------------------------

class TestSetReorderParametersWithAlert:
    @pytest.mark.asyncio
    async def test_new_stock_triggers_alert_check(self):
        """Creating NEW stock via set_reorder_parameters_async triggers alert check (line 239)."""
        mock_db = MagicMock()
        mock_alert = AsyncMock()
        with patch("app.services.stock_service.StockRepository") as MockStockRepo, \
             patch("app.services.stock_service.StockUpdateRepository") as MockUpdateRepo:
            stock_repo = AsyncMock()
            update_repo = AsyncMock()
            MockStockRepo.return_value = stock_repo
            MockUpdateRepo.return_value = update_repo
            svc = StockService(database=mock_db, alert_service=mock_alert)
            svc._stock_repository = stock_repo
            svc._stock_update_repository = update_repo

        # Stock does not exist yet
        stock_repo.find_by_item_async.return_value = None
        stock_repo.set_levels_async.return_value = make_stock()

        result = await svc.set_reorder_parameters_async("T001", "S001", "NEW-ITEM", 25.0, 50.0)

        assert result is True
        stock_repo.set_levels_async.assert_awaited_once()
        mock_alert.check_and_send_alerts.assert_called_once()
