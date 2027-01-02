"""
Unit tests for CartService.
All external dependencies (repos, tran_service, strategies) are mocked.
"""
import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock, patch

from app.services import cart_service
from app.services.cart_service import CartService
from app.services.logics import calc_subtotal_logic
from app.models.documents.cart_document import CartDocument
from app.services.strategies.sales_promo.category_promo import CategoryPromoPlugin
from app.enums.cart_status import CartStatus
from app.enums.terminal_status import TerminalStatus
from app.exceptions import (
    TerminalStatusException,
    SignInOutException,
    CartCannotCreateException,
    CartCannotSaveException,
    CartNotFoundException,
    CartScopeViolationException,
    ItemNotFoundException,
    BalanceZeroException,
    BalanceGreaterThanZeroException,
    StrategyPluginException,
    BadRequestBodyException,
)
from kugel_common.exceptions import EventBadSequenceException, NotFoundException, ServiceException
from app.models.documents.promotion_master_document import PromotionMasterDocument


def _make_terminal_info(status="Opened", staff=True, tenant_id="t1", store_code="S001", terminal_no=1, terminal_id="t1-S001-1"):
    """Create a mock terminal info document."""
    ti = MagicMock()
    ti.status = status
    ti.staff = MagicMock() if staff else None
    ti.staff_id = "staff1" if staff else None
    ti.tenant_id = tenant_id
    ti.store_code = store_code
    ti.terminal_no = terminal_no
    ti.terminal_id = terminal_id
    if staff:
        ti.staff.id = "staff1"
        ti.staff.name = "Staff One"
    ti.business_date = "2025-01-01"
    ti.business_counter = 1
    ti.open_counter = 1
    return ti


def _make_cart_doc(status="Idle", cart_id="cart-001", balance=1000.0, line_items=None):
    """Create a CartDocument with sensible defaults."""
    cart = CartDocument()
    cart.cart_id = cart_id
    cart.tenant_id = "t1"
    cart.store_code = "S001"
    cart.terminal_no = 1
    cart.status = status
    cart.balance_amount = balance
    cart.line_items = line_items or []
    cart.payments = []
    cart.sales = MagicMock()
    cart.sales.total_amount_with_tax = balance
    cart.sales.is_cancelled = False
    cart.masters = MagicMock()
    cart.masters.settings = []
    cart.masters.items = []
    cart.masters.taxes = []
    cart.taxes = []
    cart.subtotal_discounts = []
    cart.transaction_type = 1
    cart.store_name = "Test Store"
    cart.business_date = "2025-01-01"
    cart.user = MagicMock()
    return cart


def _build_service(terminal_info=None, cart_doc=None):
    """
    Build a CartService with fully mocked dependencies.
    Patches CartStrategyManager at construction time, and calc_subtotal_logic
    until the end of the test.
    """
    if terminal_info is None:
        terminal_info = _make_terminal_info()

    cart_repo = MagicMock()
    terminal_counter_repo = MagicMock()
    settings_master_repo = MagicMock()
    tax_master_repo = MagicMock()
    item_master_repo = MagicMock()
    payment_master_repo = MagicMock()
    store_info_repo = MagicMock()
    tran_service = MagicMock()

    # Setup item_master_repo defaults
    item_master_repo.item_master_documents = []
    item_master_repo.set_item_master_documents = MagicMock()
    item_master_repo.get_item_by_code_async = AsyncMock()
    # Payment masters without variants unless a test sets its own (issue #311)
    from app.models.documents.payment_master_document import PaymentMasterDocument

    payment_master_repo.get_payment_by_code_async = AsyncMock(
        side_effect=lambda code: PaymentMasterDocument(payment_code=code, description=f"Payment {code}")
    )
    settings_master_repo.set_settings_master_documents = MagicMock()
    tax_master_repo.set_tax_master_documents = MagicMock()
    tax_master_repo.tax_master_documents = []

    # If a cart_doc is provided, set up cache retrieval
    if cart_doc is not None:
        cart_repo.get_cached_cart_async = AsyncMock(return_value=cart_doc)
    cart_repo.cache_cart_async = AsyncMock()
    cart_repo.create_cart_async = AsyncMock()
    cart_repo.delete_cart_async = AsyncMock()

    # Mock store info
    store_info = MagicMock()
    store_info.store_name = "Test Store"
    store_info_repo.get_store_info_async = AsyncMock(return_value=store_info)

    settings_master_repo.get_all_settings_async = AsyncMock(return_value=[])
    tax_master_repo.load_all_taxes = AsyncMock(return_value=[])
    tran_service.create_tranlog_async = AsyncMock(return_value=MagicMock())

    # Stays active for the rest of the test; _stop_started_patches in the unit
    # conftest stops it afterwards (issue #153).
    patcher = patch(
        "app.services.cart_service.calc_subtotal_logic"
    )
    mock_subtotal_logic = patcher.start()
    mock_subtotal_logic.calc_subtotal_async = AsyncMock(side_effect=lambda cart, repo: cart)

    # Patch CartStrategyManager and PromotionMasterWebRepository to avoid file I/O
    with patch("app.services.cart_service.CartStrategyManager") as MockStrategyMgr, \
         patch("app.services.cart_service.PromotionMasterWebRepository") as MockPromoRepo:
        mock_strategy_instance = MagicMock()
        mock_strategy_instance.load_strategies.return_value = []
        MockStrategyMgr.return_value = mock_strategy_instance
        mock_promo_repo = MagicMock()
        mock_promo_repo.get_active_promotions_by_store_async = AsyncMock(return_value=[])
        MockPromoRepo.return_value = mock_promo_repo

        svc = CartService(
            terminal_info=terminal_info,
            cart_repo=cart_repo,
            terminal_counter_repo=terminal_counter_repo,
            settings_master_repo=settings_master_repo,
            tax_master_repo=tax_master_repo,
            item_master_repo=item_master_repo,
            payment_master_repo=payment_master_repo,
            store_info_repo=store_info_repo,
            tran_service=tran_service,
            cart_id="cart-001",
        )

    # Store the patcher so a test can stop it earlier and install its own
    svc._subtotal_patcher = patcher

    return svc


class TestCartServiceCreateCart:
    """Tests for create_cart_async."""

    @pytest.mark.asyncio
    async def test_create_cart_success(self):
        """Successfully create a cart when terminal is opened and staff signed in."""
        svc = _build_service()
        new_cart = _make_cart_doc(status="Initial", cart_id="new-cart-123")
        svc.cart_repo.create_cart_async = AsyncMock(return_value=new_cart)

        result = await svc.create_cart_async(
            terminal_id="t1-S001-1",
            transaction_type=1,
            user_id="user1",
            user_name="User One",
        )
        assert result == "new-cart-123"
        svc.cart_repo.create_cart_async.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_create_cart_terminal_not_opened(self):
        """Should raise TerminalStatusException when terminal is not opened."""
        ti = _make_terminal_info(status=TerminalStatus.Closed.value)
        svc = _build_service(terminal_info=ti)

        with pytest.raises(TerminalStatusException):
            await svc.create_cart_async("t1", 1, "u1", "User")

    @pytest.mark.asyncio
    async def test_create_cart_no_staff(self):
        """Should raise SignInOutException when no staff is signed in."""
        ti = _make_terminal_info(staff=False)
        svc = _build_service(terminal_info=ti)

        with pytest.raises(SignInOutException):
            await svc.create_cart_async("t1", 1, "u1", "User")

    @pytest.mark.asyncio
    async def test_create_cart_repo_failure(self):
        """Should raise CartCannotCreateException when repo fails."""
        svc = _build_service()
        svc.cart_repo.create_cart_async = AsyncMock(return_value=None)

        with pytest.raises(CartCannotCreateException):
            await svc.create_cart_async("t1", 1, "u1", "User")


class TestCartServiceGetCart:
    """Tests for get_cart_async."""

    @pytest.mark.asyncio
    async def test_get_cart_success(self):
        """Successfully retrieve cart from cache."""
        cart = _make_cart_doc()
        svc = _build_service(cart_doc=cart)

        result = await svc.get_cart_async()
        assert result.cart_id == "cart-001"

    @pytest.mark.asyncio
    async def test_get_cart_cache_miss(self):
        """A cart in neither store is not found (404), and that is no incident."""
        from app.exceptions import NotFoundException

        svc = _build_service()
        svc.cart_repo.get_cached_cart_async = AsyncMock(
            side_effect=NotFoundException("cart not found", "cache_cart", "cart-x", None)
        )
        with (
            patch("app.services.cart_service.send_fatal_error_notification", new_callable=AsyncMock) as fatal,
            pytest.raises(CartNotFoundException) as exc,
        ):
            await svc.get_cart_async()
        assert exc.value.status_code == 404
        fatal.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_failure_while_reading_is_not_reported_as_a_missing_cart(self):
        """Every failure used to become "cart not found": the cause was lost, and a
        terminal was told a cart that exists had gone."""
        svc = _build_service()
        svc.cart_repo.get_cached_cart_async = AsyncMock(side_effect=AttributeError("boom"))
        with (
            patch("app.services.cart_service.send_fatal_error_notification", new_callable=AsyncMock) as fatal,
            pytest.raises(AttributeError),
        ):
            await svc.get_cart_async()
        fatal.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_signed_out_terminal_is_refused_before_the_cart_is_read(self):
        """As the carried path refuses it, and with the same exception."""
        svc = _build_service(terminal_info=_make_terminal_info(staff=False), cart_doc=_make_cart_doc())
        with (
            patch("app.services.cart_service.send_fatal_error_notification", new_callable=AsyncMock) as fatal,
            pytest.raises(SignInOutException) as exc,
        ):
            await svc.get_cart_async()
        assert exc.value.status_code == 400
        svc.cart_repo.get_cached_cart_async.assert_not_awaited()
        fatal.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tenant_id, store_code", [("t2", "S001"), ("t1", "S002")])
    async def test_cart_of_another_tenant_or_store_is_refused(self, tenant_id, store_code):
        """The cache is keyed by cart_id alone; the cart's own tenant and store decide who may use it."""
        cart = _make_cart_doc()
        cart.tenant_id = tenant_id
        cart.store_code = store_code
        svc = _build_service(cart_doc=cart)

        with pytest.raises(CartScopeViolationException) as exc:
            await svc.get_cart_async()
        assert exc.value.status_code == 403

    @pytest.mark.asyncio
    async def test_cart_of_another_register_in_the_store_is_allowed(self):
        cart = _make_cart_doc()
        cart.terminal_no = 2
        svc = _build_service(cart_doc=cart)

        result = await svc.get_cart_async()
        assert result.cart_id == "cart-001"


class TestCartServiceAddItem:
    """Tests for add_item_to_cart_async."""

    @pytest.mark.asyncio
    async def test_add_item_success(self):
        """Successfully add an item to the cart."""
        cart = _make_cart_doc(status="Idle")
        svc = _build_service(cart_doc=cart)
        # Set state to Idle so add_item is allowed
        svc.state_manager.set_state(CartStatus.Idle.value)

        mock_item = MagicMock()
        mock_item.item_code = "ITEM001"
        mock_item.category_code = "CAT01"
        mock_item.description = "Test Item"
        mock_item.description_short = "TI"
        mock_item.store_price = 500.0
        mock_item.unit_price = 500.0
        mock_item.tax_code = "T01"
        mock_item.is_discount_restricted = False
        svc.item_master_repo.get_item_by_code_async = AsyncMock(return_value=mock_item)

        add_list = [{"item_code": "ITEM001", "unit_price": None, "quantity": 2}]
        result = await svc.add_item_to_cart_async(add_list)
        assert len(result.line_items) == 1
        assert result.line_items[0].item_code == "ITEM001"
        assert result.line_items[0].quantity == 2

    @pytest.mark.asyncio
    async def test_add_item_not_found(self):
        """Should raise ItemNotFoundException when item code is not in master."""
        cart = _make_cart_doc(status="Idle")
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Idle.value)
        svc.item_master_repo.get_item_by_code_async = AsyncMock(
            side_effect=NotFoundException("not found", "item_master", "BAD")
        )

        with pytest.raises(ItemNotFoundException):
            await svc.add_item_to_cart_async([{"item_code": "BAD", "unit_price": 100, "quantity": 1}])


class TestCartServiceCancelLineItem:
    """Tests for cancel_line_item_from_cart_async."""

    @pytest.mark.asyncio
    async def test_cancel_line_item_success(self):
        """Successfully cancel a line item."""
        line_item = MagicMock()
        line_item.line_no = 1
        line_item.is_cancelled = False
        cart = _make_cart_doc(status="EnteringItem", line_items=[line_item])
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.EnteringItem.value)

        result = await svc.cancel_line_item_from_cart_async(line_no=1)
        assert result.line_items[0].is_cancelled is True


class TestCartServiceLineNo:
    """Issue #137: lineNo comes from the URL and used to be a raw list index."""

    @staticmethod
    def _line(line_no):
        item = MagicMock()
        item.line_no = line_no
        item.is_cancelled = False
        return item

    @pytest.mark.asyncio
    @pytest.mark.parametrize("line_no", [0, -1, 3, 99])
    @pytest.mark.parametrize(
        "operation",
        [
            lambda svc, n: svc.cancel_line_item_from_cart_async(line_no=n),
            lambda svc, n: svc.update_line_item_quantity_in_cart_async(line_no=n, quantity=5),
            lambda svc, n: svc.update_line_item_unit_price_in_cart_async(line_no=n, unit_price=10.0),
            lambda svc, n: svc.add_discount_to_line_item_in_cart_async(
                line_no=n, add_discount_list=[{"discount_type": "DiscountAmount", "discount_value": 10, "discount_detail": ""}]
            ),
        ],
        ids=["cancel", "quantity", "unit_price", "discount"],
    )
    async def test_a_line_number_that_names_no_line_is_refused(self, operation, line_no):
        """0 and negative numbers wrapped round to the last lines and changed
        one the client never named; past the end raised IndexError (500)."""
        from app.exceptions import LineItemNotFoundException

        first, second = self._line(1), self._line(2)
        cart = _make_cart_doc(status="EnteringItem", line_items=[first, second])
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.EnteringItem.value)

        with pytest.raises(LineItemNotFoundException):
            await operation(svc, line_no)

        assert first.is_cancelled is False and second.is_cancelled is False
        svc.cart_repo.cache_cart_async.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_the_named_line_is_the_one_changed(self):
        first, second = self._line(1), self._line(2)
        cart = _make_cart_doc(status="EnteringItem", line_items=[first, second])
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.EnteringItem.value)

        await svc.cancel_line_item_from_cart_async(line_no=2)

        assert second.is_cancelled is True
        assert first.is_cancelled is False


class TestCartServiceSubtotal:
    """Tests for subtotal_async."""

    @pytest.mark.asyncio
    async def test_subtotal_success(self):
        """Successfully calculate subtotal and move to Paying state."""
        cart = _make_cart_doc(status="EnteringItem")
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.EnteringItem.value)

        result = await svc.subtotal_async()
        assert result is not None
        # Verify cache was called with Paying status
        svc.cart_repo.cache_cart_async.assert_awaited_once()


class TestCartServiceAddDiscountToLineItem:
    """Tests for add_discount_to_line_item_in_cart_async."""

    @pytest.mark.asyncio
    async def test_add_discount_to_line_item_success(self):
        """Successfully add a discount to a line item."""
        line_item = MagicMock()
        line_item.line_no = 1
        cart = _make_cart_doc(status="EnteringItem", line_items=[line_item])
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.EnteringItem.value)

        with patch("app.services.cart_service.add_discount_to_cart_logic") as mock_logic:
            mock_logic.add_discount_to_line_item_async = AsyncMock()
            result = await svc.add_discount_to_line_item_in_cart_async(
                line_no=1, add_discount_list=[{"type": "percent", "value": 10}]
            )
            assert result is not None


class TestCartServiceAddDiscountToCart:
    """Tests for add_discount_to_cart_async."""

    @pytest.mark.asyncio
    async def test_add_discount_to_cart_success(self):
        """Successfully add a discount to the cart."""
        cart = _make_cart_doc(status="Paying")
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        with patch("app.services.cart_service.add_discount_to_cart_logic") as mock_logic:
            mock_logic.add_discount_to_cart_async = AsyncMock()
            result = await svc.add_discount_to_cart_async(
                add_discount_list=[{"type": "amount", "value": 100}]
            )
            assert result is not None


class TestCartServicePayment:
    """Tests for add_payment_to_cart_async."""

    @pytest.mark.asyncio
    async def test_add_payment_success(self):
        """Successfully add a payment."""
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        mock_pay_strategy = MagicMock()
        mock_pay_strategy.payment_code = "01"
        mock_pay_strategy.pay = AsyncMock(return_value=cart)
        svc.payment_strategies = [mock_pay_strategy]

        result = await svc.add_payment_to_cart_async(
            [{"payment_code": "01", "amount": 1000, "detail": None}]
        )
        assert result is not None
        mock_pay_strategy.pay.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_add_payment_balance_zero(self):
        """Should raise BalanceZeroException when balance is already 0."""
        cart = _make_cart_doc(status="Paying", balance=0.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        svc.payment_strategies = []

        with pytest.raises(BalanceZeroException):
            await svc.add_payment_to_cart_async(
                [{"payment_code": "01", "amount": 100, "detail": None}]
            )

    @pytest.mark.asyncio
    async def test_add_payment_strategy_not_found(self):
        """Should raise StrategyPluginException when payment code has no strategy."""
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        svc.payment_strategies = []  # No strategies loaded

        with pytest.raises(StrategyPluginException):
            await svc.add_payment_to_cart_async(
                [{"payment_code": "99", "amount": 1000, "detail": None}]
            )

    @pytest.mark.asyncio
    async def test_add_payment_without_payment_master_is_not_found(self):
        """A code with a strategy but no payment master stays a 404, not a 500 ServiceException."""
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        not_found = NotFoundException(
            message="payment not found for id 11", collection_name="payment web", find_key="11"
        )
        mock_pay_strategy = MagicMock()
        mock_pay_strategy.payment_code = "11"
        mock_pay_strategy.pay = AsyncMock(side_effect=not_found)
        svc.payment_strategies = [mock_pay_strategy]

        with pytest.raises(NotFoundException) as exc_info:
            await svc.add_payment_to_cart_async(
                [{"payment_code": "11", "amount": 1000, "detail": None}]
            )
        assert exc_info.value is not_found
        assert exc_info.value.status_code == 404

    @pytest.mark.asyncio
    async def test_a_payment_over_its_limit_is_answered_as_itself(self):
        """403017 passes through as a 400, not wrapped into a 500 ServiceException (issue #309)."""
        from app.exceptions import PaymentLimitExceededException

        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        refused = PaymentLimitExceededException("over the limit")
        mock_pay_strategy = MagicMock()
        mock_pay_strategy.payment_code = "11"
        mock_pay_strategy.pay = AsyncMock(side_effect=refused)
        svc.payment_strategies = [mock_pay_strategy]

        with pytest.raises(PaymentLimitExceededException) as exc_info:
            await svc.add_payment_to_cart_async(
                [{"payment_code": "11", "amount": 1000, "detail": None}]
            )
        assert exc_info.value is refused
        assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_add_payment_other_failure_is_service_exception(self):
        """Any other failure inside a strategy is still wrapped as a ServiceException."""
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        mock_pay_strategy = MagicMock()
        mock_pay_strategy.payment_code = "01"
        mock_pay_strategy.pay = AsyncMock(side_effect=RuntimeError("boom"))
        svc.payment_strategies = [mock_pay_strategy]

        with pytest.raises(ServiceException) as exc_info:
            await svc.add_payment_to_cart_async(
                [{"payment_code": "01", "amount": 1000, "detail": None}]
            )
        assert not isinstance(exc_info.value, NotFoundException)


class TestCartServicePaymentVariant:
    """add_payment_to_cart_async decides each payment's variant before any strategy runs (issue #311)."""

    @staticmethod
    def _payment_master(code, *variants):
        from app.models.documents.payment_master_document import PaymentMasterDocument, PaymentVariant

        return PaymentMasterDocument(
            payment_code=code,
            description="Cashless",
            variants=[PaymentVariant(variant_code=v, name=v.title(), is_active=True) for v in variants],
        )

    @staticmethod
    def _recording_strategy(code, cart):
        """A strategy that records a line with whatever variant it is given."""

        async def pay(cart_doc, payment_code, amount, detail=None, **kwargs):
            line = CartDocument.Payment(
                payment_no=len(cart_doc.payments) + 1,
                payment_code=payment_code,
                amount=amount,
                description=kwargs.get("variant_name") or "Cashless",
                variant_code=kwargs.get("variant_code"),
                builtin_description=kwargs.get("builtin_description"),
            )
            cart_doc.payments.append(line)
            return cart_doc

        strategy = MagicMock()
        strategy.payment_code = code
        strategy.pay = AsyncMock(side_effect=pay)
        return strategy

    @pytest.mark.asyncio
    async def test_the_variant_is_passed_to_the_strategy(self):
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(
            return_value=self._payment_master("11", "VISA", "PAYPAY")
        )
        strategy = self._recording_strategy("11", cart)
        svc.payment_strategies = [strategy]

        await svc.add_payment_to_cart_async(
            [{"payment_code": "11", "amount": 1000, "detail": None, "variant_code": "PAYPAY"}]
        )

        kwargs = strategy.pay.await_args.kwargs
        assert (kwargs["variant_code"], kwargs["variant_name"], kwargs["builtin_description"]) == (
            "PAYPAY",
            "Paypay",
            "Cashless",
        )
        assert cart.payments[-1].variant_code == "PAYPAY"

    @pytest.mark.asyncio
    async def test_a_refused_second_variant_runs_no_strategy_and_saves_nothing(self):
        from app.exceptions import PaymentVariantNotFoundException

        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(
            return_value=self._payment_master("11", "VISA", "PAYPAY")
        )
        strategy = self._recording_strategy("11", cart)
        svc.payment_strategies = [strategy]

        with pytest.raises(PaymentVariantNotFoundException):
            await svc.add_payment_to_cart_async(
                [
                    {"payment_code": "11", "amount": 500, "detail": None, "variant_code": "VISA"},
                    {"payment_code": "11", "amount": 500, "detail": None, "variant_code": "JCB"},
                ]
            )

        strategy.pay.assert_not_awaited()
        svc.cart_repo.cache_cart_async.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_several_active_variants_need_one_to_be_given(self):
        from app.exceptions import PaymentVariantRequiredException

        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(
            return_value=self._payment_master("11", "VISA", "PAYPAY")
        )
        svc.payment_strategies = [self._recording_strategy("11", cart)]

        with pytest.raises(PaymentVariantRequiredException) as exc_info:
            await svc.add_payment_to_cart_async([{"payment_code": "11", "amount": 1000, "detail": None}])
        assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_a_strategy_that_drops_the_variant_is_refused(self):
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        svc.payment_master_repo.get_payment_by_code_async = AsyncMock(return_value=self._payment_master("11", "VISA"))

        async def pay_ignoring_variant(cart_doc, payment_code, amount, detail=None, **kwargs):
            cart_doc.payments.append(CartDocument.Payment(payment_no=1, payment_code=payment_code, amount=amount))
            return cart_doc

        strategy = MagicMock()
        strategy.payment_code = "11"
        strategy.pay = AsyncMock(side_effect=pay_ignoring_variant)
        svc.payment_strategies = [strategy]

        with pytest.raises(ServiceException):
            await svc.add_payment_to_cart_async([{"payment_code": "11", "amount": 1000, "detail": None}])
        svc.cart_repo.cache_cart_async.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_method_without_variants_records_as_before(self):
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        strategy = self._recording_strategy("01", cart)
        svc.payment_strategies = [strategy]

        await svc.add_payment_to_cart_async([{"payment_code": "01", "amount": 1000, "detail": None}])

        assert strategy.pay.await_args.kwargs["variant_code"] is None
        assert cart.payments[-1].variant_code is None


class TestCartServicePaymentAmount:
    """A sale's payment takes money in: an amount of zero or less is refused, with nothing recorded."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("amount", [0, -1, -1000])
    async def test_an_amount_not_above_zero_is_refused(self, amount):
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        strategy = TestCartServicePaymentVariant._recording_strategy("01", cart)
        svc.payment_strategies = [strategy]

        with pytest.raises(BadRequestBodyException):
            await svc.add_payment_to_cart_async([{"payment_code": "01", "amount": amount, "detail": None}])

        strategy.pay.assert_not_awaited()
        svc.cart_repo.cache_cart_async.assert_not_awaited()
        assert cart.payments == []
        assert cart.balance_amount == 1000.0

    @pytest.mark.asyncio
    async def test_one_bad_amount_refuses_the_whole_request(self):
        """The good payment before it is not recorded either."""
        cart = _make_cart_doc(status="Paying", balance=1000.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)
        strategy = TestCartServicePaymentVariant._recording_strategy("01", cart)
        svc.payment_strategies = [strategy]

        with pytest.raises(BadRequestBodyException):
            await svc.add_payment_to_cart_async(
                [
                    {"payment_code": "01", "amount": 500, "detail": None},
                    {"payment_code": "01", "amount": -500, "detail": None},
                ]
            )

        strategy.pay.assert_not_awaited()
        svc.cart_repo.cache_cart_async.assert_not_awaited()
        assert cart.payments == []
        assert cart.balance_amount == 1000.0


class TestCartServiceBill:
    """Tests for bill_async."""

    @pytest.mark.asyncio
    async def test_bill_success(self):
        """Successfully finalize a transaction."""
        cart = _make_cart_doc(status="Paying", balance=0.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        result = await svc.bill_async()
        assert result is not None
        svc.tran_service.create_tranlog_async.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_bill_balance_greater_than_zero(self):
        """Should raise BalanceGreaterThanZeroException when balance > 0."""
        cart = _make_cart_doc(status="Paying", balance=500.0)
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        with pytest.raises(BalanceGreaterThanZeroException):
            await svc.bill_async()


class TestCartServiceCancelTransaction:
    """Tests for cancel_transaction_async."""

    @pytest.mark.asyncio
    async def test_cancel_transaction_success(self):
        """Successfully cancel a transaction."""
        cart = _make_cart_doc(status="Idle")
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Idle.value)

        result = await svc.cancel_transaction_async()
        assert result.sales.is_cancelled is True
        svc.tran_service.create_tranlog_async.assert_awaited_once()


class TestCartServiceResumeItemEntry:
    """Tests for resume_item_entry_async."""

    @pytest.mark.asyncio
    async def test_resume_item_entry_success(self):
        """Successfully resume item entry from paying state."""
        cart = _make_cart_doc(status="Paying")
        cart.payments = [MagicMock(), MagicMock()]
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        result = await svc.resume_item_entry_async()
        assert result.payments == []

    @pytest.mark.asyncio
    async def test_the_change_of_the_cleared_payments_goes_with_them(self):
        """A cash payment over the balance left change; with the payment gone, so is the change."""
        cart = _make_cart_doc(status="Paying")
        cart.payments = [MagicMock()]
        cart.sales.change_amount = 500.0
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.Paying.value)

        result = await svc.resume_item_entry_async()
        assert result.payments == []
        assert result.sales.change_amount == 0


class TestCartServiceUpdateLineItem:
    """Tests for update_line_item_quantity and update_line_item_unit_price."""

    @pytest.mark.asyncio
    async def test_update_quantity_success(self):
        """Successfully update line item quantity."""
        line_item = MagicMock()
        line_item.line_no = 1
        line_item.quantity = 1
        cart = _make_cart_doc(status="EnteringItem", line_items=[line_item])
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.EnteringItem.value)

        result = await svc.update_line_item_quantity_in_cart_async(line_no=1, quantity=5)
        assert result.line_items[0].quantity == 5

    @pytest.mark.asyncio
    async def test_update_unit_price_success(self):
        """Successfully update line item unit price."""
        line_item = MagicMock()
        line_item.line_no = 1
        line_item.unit_price = 100.0
        line_item.is_unit_price_changed = False
        cart = _make_cart_doc(status="EnteringItem", line_items=[line_item])
        svc = _build_service(cart_doc=cart)
        svc.state_manager.set_state(CartStatus.EnteringItem.value)

        result = await svc.update_line_item_unit_price_in_cart_async(line_no=1, unit_price=150.0)
        assert result.line_items[0].unit_price == 150.0
        assert result.line_items[0].is_unit_price_changed is True
        assert result.line_items[0].unit_price_original == 100.0


class TestCartServiceCacheFailure:
    """Tests for cache save/get failures."""

    @pytest.mark.asyncio
    async def test_cache_save_failure_raises_exception(self):
        """Should raise CartCannotSaveException when cache save fails."""
        svc = _build_service()
        new_cart = _make_cart_doc(status="Initial", cart_id="new-cart")
        svc.cart_repo.create_cart_async = AsyncMock(return_value=new_cart)
        svc.cart_repo.cache_cart_async = AsyncMock(side_effect=Exception("cache error"))

        with patch("app.services.cart_service.send_fatal_error_notification", new_callable=AsyncMock):
            with pytest.raises(CartCannotSaveException):
                await svc.create_cart_async("t1", 1, "u1", "User")


class TestCartServiceGetCurrentCart:
    """Tests for get_current_cart."""

    def test_get_current_cart_returns_none_initially(self):
        """current_cart should be None before any cart is loaded."""
        svc = _build_service()
        assert svc.get_current_cart() is None

    def test_get_current_cart_after_set(self):
        """current_cart should return the set cart."""
        svc = _build_service()
        mock_cart = MagicMock()
        svc.current_cart = mock_cart
        assert svc.get_current_cart() is mock_cart


class TestCartServiceApplySalesPromotions:
    """Tests for _apply_sales_promotions_async."""

    @pytest.mark.asyncio
    async def test_apply_promotions_matching_phase(self):
        """Should apply promotions matching the phase."""
        cart = _make_cart_doc()
        cart.masters.promotions = []
        svc = _build_service(cart_doc=cart)

        mock_promo = MagicMock()
        mock_promo.execution_phase = "line_item"
        mock_promo.apply = AsyncMock(return_value=cart)
        svc.sales_promo_strategies = [mock_promo]

        result = await svc._apply_sales_promotions_async(cart, phase="line_item")
        mock_promo.apply.assert_awaited_once_with(cart, promotions=[])
        assert result is cart

    @pytest.mark.asyncio
    async def test_apply_promotions_skips_non_matching_phase(self):
        """Should skip promotions not matching the phase."""
        cart = _make_cart_doc()
        cart.masters.promotions = []
        svc = _build_service(cart_doc=cart)

        mock_promo = MagicMock()
        mock_promo.execution_phase = "subtotal"
        mock_promo.apply = AsyncMock()
        svc.sales_promo_strategies = [mock_promo]

        await svc._apply_sales_promotions_async(cart, phase="line_item")
        mock_promo.apply.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_apply_promotions_continues_on_error(self):
        """Should continue processing even if a promotion raises an exception."""
        cart = _make_cart_doc()
        cart.masters.promotions = []
        svc = _build_service(cart_doc=cart)

        bad_promo = MagicMock()
        bad_promo.execution_phase = "line_item"
        bad_promo.promotion_type = "bad"
        bad_promo.apply = AsyncMock(side_effect=Exception("promo error"))

        good_promo = MagicMock()
        good_promo.execution_phase = "line_item"
        good_promo.apply = AsyncMock(return_value=cart)

        svc.sales_promo_strategies = [bad_promo, good_promo]

        result = await svc._apply_sales_promotions_async(cart, phase="line_item")
        good_promo.apply.assert_awaited_once()
        assert result is cart
        assert [f.promotion_type for f in cart.promotion_failures] == ["bad"]

    @pytest.mark.asyncio
    async def test_a_promotion_that_fails_part_way_leaves_no_discount_behind(self):
        """Issue #408: it failed on the second line, and the first kept its discount."""

        class FailsOnTheSecondLine(CategoryPromoPlugin):
            def _apply_promotion_to_line_item(self, line_item, promotion_info):
                if line_item.line_no == 2:
                    raise RuntimeError("broken")
                super()._apply_promotion_to_line_item(line_item, promotion_info)

        by_hand = CartDocument.DiscountInfo(seq_no=1, discount_type="DiscountAmount", discount_value=5.0)
        cart = _make_cart_doc()
        cart.line_items = [
            CartDocument.CartLineItem(line_no=n, category_code="001", unit_price=100.0, quantity=1, discounts=discounts)
            for n, discounts in ((1, [by_hand]), (2, []))
        ]
        cart.masters.promotions = [
            PromotionMasterDocument(
                promotion_code="P1",
                promotion_type="category_discount",
                name="P",
                detail={"targetCategoryCodes": ["001"], "discountRate": 10.0},
            )
        ]
        svc = _build_service(cart_doc=cart)
        svc.sales_promo_strategies = [FailsOnTheSecondLine()]

        result = await svc._apply_sales_promotions_async(cart, phase="line_item")

        assert [[d.discount_value for d in line.discounts] for line in result.line_items] == [[5.0], []]
        assert [(f.promotion_type, f.promotion_code) for f in result.promotion_failures] == [("category_discount", None)]


class TestCartServicePromotionFetch:
    """Tests for promotion master fetch during cart creation (FR-3, FR-4)."""

    @pytest.mark.asyncio
    async def test_create_cart_fails_when_promotion_fetch_fails(self):
        """Should raise CartCannotCreateException when promotion fetch fails (FR-3)."""
        svc = _build_service()
        svc.promotion_master_repo.get_active_promotions_by_store_async = AsyncMock(
            side_effect=Exception("master-data unavailable")
        )

        with pytest.raises(CartCannotCreateException):
            await svc.create_cart_async("t1", 1, "u1", "User")

    @pytest.mark.asyncio
    async def test_create_cart_succeeds_with_zero_promotions(self):
        """Cart creation succeeds when no active promotions exist (FR-4)."""
        svc = _build_service()
        svc.promotion_master_repo.get_active_promotions_by_store_async = AsyncMock(return_value=[])
        new_cart = _make_cart_doc(status="Initial", cart_id="new-cart-456")
        svc.cart_repo.create_cart_async = AsyncMock(return_value=new_cart)

        result = await svc.create_cart_async("t1", 1, "u1", "User")
        assert result == "new-cart-456"
        svc.cart_repo.create_cart_async.assert_awaited_once()


class TestCartServicePromotionCacheFlow:
    """End-to-end test for promotion cache: fetch at cart creation → embed → use during item entry."""

    @pytest.mark.asyncio
    async def test_promotions_fetched_at_creation_and_passed_to_plugin_on_subtotal(self):
        """
        Verifies the full cache flow:
        1. create_cart_async fetches promotions and passes them to cart_repo
        2. _apply_sales_promotions_async reads promotions from cart_doc.masters
        3. plugin.apply() receives those promotions as a parameter
        """
        # Setup: promotion data that will be fetched at cart creation
        mock_promotions = [PromotionMasterDocument(
            promotion_code="PROMO-01",
            promotion_type="category_discount",
            name="Test Promo",
        )]

        svc = _build_service()
        svc.promotion_master_repo.get_active_promotions_by_store_async = AsyncMock(
            return_value=mock_promotions
        )

        # Create a cart that stores promotions in masters
        created_cart = CartDocument()
        created_cart.cart_id = "cache-test-cart"
        created_cart.status = "Idle"
        created_cart.masters = CartDocument.ReferenceMasters(
            promotions=mock_promotions,
        )
        svc.cart_repo.create_cart_async = AsyncMock(return_value=created_cart)

        # Step 1: Create cart — promotions should be fetched and passed to repo
        cart_id = await svc.create_cart_async("t1", 1, "u1", "User")
        assert cart_id == "cache-test-cart"

        # Verify promotion_master was passed to cart_repo.create_cart_async
        call_kwargs = svc.cart_repo.create_cart_async.call_args
        assert call_kwargs.kwargs.get("promotion_master") == mock_promotions

        # Step 2: Simulate subtotal with a plugin — verify promotions flow from cart.masters
        mock_plugin = MagicMock()
        mock_plugin.execution_phase = "line_item"
        mock_plugin.apply = AsyncMock(return_value=created_cart)
        svc.sales_promo_strategies = [mock_plugin]

        await svc._apply_sales_promotions_async(created_cart, phase="line_item")

        # Step 3: Verify plugin received the same promotions that were embedded at creation
        mock_plugin.apply.assert_awaited_once_with(created_cart, promotions=mock_promotions)

        # Verify: promotion repo was called only once (at cart creation), not during subtotal
        svc.promotion_master_repo.get_active_promotions_by_store_async.assert_awaited_once()


class TestBuildServiceDoesNotLeak:
    """_build_service's patch must not outlive the test that called it (issue #153)."""

    def test_1_the_subtotal_logic_is_mocked_during_a_test(self):
        _build_service()
        assert isinstance(cart_service.calc_subtotal_logic, MagicMock)

    def test_2_the_subtotal_logic_is_real_again_in_the_next_test(self):
        assert cart_service.calc_subtotal_logic is calc_subtotal_logic
