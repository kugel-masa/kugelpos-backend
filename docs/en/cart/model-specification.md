# Cart Service Model Specification

## Overview

The Cart service manages shopping cart operations and transaction processing for the Kugelpos POS system. It implements cart lifecycle management through state machine patterns, dual storage strategy (Dapr State Store + MongoDB), plugin architecture (payment & promotion), and event-driven communication. Since phase 2 (issue #156) the client holds the cart as a signed snapshot and server-side storage is no longer the authority ([Client-Carried Cart](./client-carried-cart.md)).

## Database Document Models

### 1. CartDocument (Active Shopping Cart)

Document storing state machine-managed active shopping carts.

**Collection Name:** `cache_cart`

**Inheritance:** `BaseDocumentModel`

**Field Definitions:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| cart_id | string | ✓ | Unique UUID cart identifier |
| tenant_id | string | ✓ | Tenant identifier |
| store_code | string | ✓ | Store code |
| terminal_no | integer | ✓ | Terminal number |
| receipt_no | integer | - | Receipt number |
| transaction_no | integer | - | Transaction number |
| transaction_type | integer | - | Transaction type |
| user | UserInfoDocument | - | User information |
| staff | StaffDocument | - | Staff information |
| sales | SalesDocument | - | Sales summary information |
| cart_status | string | ✓ | Cart state (Initial/Idle/EnteringItem/Paying/Completed/Cancelled) |
| generate_date_time | datetime | - | Cart generation date/time |
| business_date | string | - | Business date (YYYYMMDD) |
| subtotal_amount | float | - | Sum of the non-cancelled line amounts: after line discounts, before subtotal discounts and external tax |
| total_amount | float | - | Total after all discounts, excluding external tax (held in `sales`; `sales.total_amount_with_tax` adds the external tax) |
| total_quantity | integer | - | Total quantity |
| total_discount_amount | float | - | Total discount amount |
| deposit_amount | float | - | Deposit amount |
| change_amount | float | - | Change amount |
| balance_amount | float | - | Balance amount |
| line_items | array[LineItemDocument] | - | Cart item details |
| payments | array[PaymentDocument] | - | Payment information |
| taxes | array[TaxDocument] | - | Tax calculation information |
| subtotal_discounts | array[DiscountInfoDocument] | - | Subtotal level discounts |
| is_voided | boolean | - | Void flag |
| is_refunded | boolean | - | Refund flag |
| masters | ReferenceMasters | - | Master data cache |
| receipt_text | string | - | Receipt text |
| journal_text | string | - | Journal text |
| receipts | array[ReceiptDocument] | - | Documents to print, the customer's first; see [Documents to Print](../commons/common-function-spec.md#documents-to-print-receipt_documentpy) |
| seq | integer | - | Per-open-session transaction sequence; 0 until the first finalize (#156) |
| revision | integer | - | Monotonic cart revision, incremented once per issued snapshot (#165) |
| carry_snapshot | boolean | - | Which way the client opened this cart (#192); see below |
| receipt_counter | integer | - | The terminal's running receipt counter, from which the printed number is derived (#166) |
| transaction_datetime | string | - | Client-stamped transaction time (set at bill); source of the tranlog's generate_date_time |
| cache_store | string | - | Where a cache-path cart lives: `redis` or `mongodb`, fixed at creation (None = `redis`); see *Where a cache-path cart lives* |

**What the client carries (issue #156 onward):**

The last five fields above are all part of the **signed snapshot the client holds**. The
signature covers them, so the server can tell which generation of the cart a terminal is
holding, and which way it was opened, without reading the cache.

- `seq` / `receipt_counter` / `transaction_datetime` exist for **deterministic numbering and
  time**: a retry records the same values whichever backend it reaches (FR-012). The printed
  receipt number is not accepted from the terminal — the server derives it from
  `receipt_counter` and the configured range (#208).
- `revision` makes **rollback visible after the fact**. An older envelope carries a lower
  number. A stateless backend cannot know the high-water mark without a per-request write, so
  this is detection, not synchronous refusal (#165).
- `carry_snapshot` is **declared at creation** because the server cannot infer it (there is
  nothing to carry yet):
  - `True` — carried. **Nothing is written to the cache**, so a snapshot-less request finds no
    cart and is refused by that alone
  - `False` — not carried. Presenting it as a snapshot is refused, because the cache copy it
    would leave behind is what a later snapshot-less request would silently continue from
  - `None` — a cart created before this field existed; neither is refused

**LineItemDocument Sub-document:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| line_no | integer | ✓ | Line item number |
| item_code | string | ✓ | Item code |
| item_name | string | - | Item name |
| unit_price | float | ✓ | Unit price |
| unit_price_original | float | - | Original unit price |
| is_unit_price_changed | boolean | - | Unit price changed flag |
| quantity | float | ✓ | Quantity |
| amount | float | - | Amount |
| discount_amount | float | - | Discount amount |
| tax_amount | float | - | Tax amount |
| discounts | array[DiscountInfoDocument] | - | Line item level discounts |
| item_details | dict | - | Additional item information |
| image_urls | array[string] | - | Item image URLs |
| is_discount_restricted | boolean | - | Discount restriction flag |
| is_cancelled | boolean | - | Cancellation flag |

**PaymentDocument Sub-document:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| payment_no | integer | ✓ | Payment number |
| payment_code | string | ✓ | Payment method code |
| payment_name | string | - | Name of the line: the variant's name when recorded with a variant, otherwise the payment method's |
| payment_amount | float | ✓ | Payment amount |
| payment_detail | string | - | Payment details: the request's `detail`, or without one the payment terminal's result as JSON; see [Payment terminal results](#payment-terminal-results) |
| variant_code | string | - | Variant (sub-code) the line was recorded with; null without one (issue #311) |
| builtin_payment_name | string | - | The payment method's name at the time of the sale (issue #311) |

In the stored cart and the transaction log the line's name is `description` and the method's name `builtin_description`. The terminal's result is `external_payment_detail` (a JSON string) and the client's id of the payment `payment_txn_id`, each null when it was not sent (issue #207). An answer gives both in `paymentDetail`, as one JSON string, when there is a result and the client sent no `detail`.

**TaxDocument Sub-document:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| tax_no | integer | ✓ | Tax number |
| tax_code | string | - | Tax code |
| tax_type | string | ✓ | Tax type |
| tax_name | string | - | Tax name |
| tax_amount | float | ✓ | Tax amount |
| target_amount | float | - | Taxable amount |
| target_quantity | integer | - | Taxable quantity |

**Indexes:**
- cart_id (unique)
- created_at (TTL, expiring after `CACHE_CART_TTL_SECONDS`)

The TTL matches the Redis `cartstore` TTL and clears carts left in MongoDB that were never finished. It is
keyed on `created_at` rather than `updated_at`, which can be None on first insert and would
leave such documents unexpired.

### 2. TranlogDocument (Transaction History)

Document storing completed transaction records.

**Collection Name:** `log_tran`

**Inheritance:** `BaseDocumentModel`

**Field Definitions:**

Same field structure as CartDocument plus:

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| invoice_issue_no | string | - | Invoice issue number |

**Indexes:**
- Unique: (tenant_id, store_code, terminal_no, business_counter, transaction_no)
- Unique, partial (only where `cart_id` is a string): (tenant_id, store_code, cart_id)
- Non-unique: (tenant_id, store_code, terminal_no, receipt_counter)

**`cart_id` is the transaction identity (issue #156).** `transaction_no` became the per-open
`seq` and is no longer unique on its own (a daily open resets it to 1), so the numbering tuple
includes `business_counter`. Deduplicating a repeated finalize is the partial-unique `cart_id`
index's job.

The `receipt_counter` index is **deliberately not unique**. The counter is client-owned and the
backend cannot enforce it, and gaps are expected where a terminal was replaced or an
offline-finalized transaction never arrived. It serves the high-water lookup a replacement
terminal is reseeded from, and the audit query that walks for holes.

**Revenue stamp (`sales.is_stamp_duty_applied` / `stamp_duty_target_amount` / `stamp_duty_amount`).**
A stamp is due on a receipt for money received, so only a completed normal sale (`101`, not
cancelled) is judged; a cancelled cart, a return and a void carry none (a return or void starts as
a copy of the sale, and the copy's stamp is cleared). The amount it is levied on is the cash
received, tax-exclusive:

    x = floor(c × (G − T) ÷ G)     c: cash paid, G: total with tax, T: total tax

All cash, x is the total without tax; with another tender, only the cash share counts. The first
tier of `STAMP_DUTY_MASTER` whose lower bound is at most x is taken, and x is what is recorded as
`stamp_duty_target_amount`. Computed in Decimal and floored at the end.

### 3. TransactionStatusDocument (Transaction Status Tracking)

Document tracking void and return operations.

**Collection Name:** `status_tran`

**Inheritance:** `BaseDocumentModel`

**Field Definitions:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| tenant_id | string | ✓ | Tenant identifier |
| store_code | string | ✓ | Store code |
| terminal_no | integer | ✓ | Terminal number |
| business_counter | integer | - | Business counter; with `transaction_no` it forms the identity (#156) |
| transaction_no | string | ✓ | Transaction number (the per-open seq on the carried path) |
| is_voided | boolean | - | Void status flag |
| is_refunded | boolean | - | Refund status flag |
| void_transaction_no | string | - | Void transaction number |
| void_date_time | datetime | - | Void date/time |
| void_staff_id | string | - | Void executing staff ID |
| return_transaction_no | string | - | Return transaction number |
| return_date_time | datetime | - | Return date/time |
| return_staff_id | string | - | Return executing staff ID |

**Indexes:**
- Unique: (tenant_id, store_code, terminal_no, business_counter, transaction_no)

`business_counter` is in the key because `transaction_no` became a `seq` that repeats every open
session (#156). Without it, one session's void/refund status collides with the same-numbered
transaction of another — a daily open resets seq to 1, so day 2's first sale would read day 1's
status. It mirrors the tranlog numbering tuple.

### 4. TerminalCounterDocument (Terminal Sequence Counters)

Document managing terminal-specific sequence counters.

**Collection Name:** `info_terminal_counter`

**Inheritance:** `BaseDocumentModel`

**Field Definitions:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| terminal_id | string | ✓ | Terminal identifier |
| count_dic | dict | ✓ | Counter dictionary |

**Counter Types:**
- transaction_no: Transaction number counter
- receipt_no: Receipt number counter

**Indexes:**
- terminal_id (unique)

### 5. TranlogDeliveryStatus (Message Delivery Tracking)

Document tracking pub/sub message delivery status.

**Collection Name:** `status_tran_delivery`

**Inheritance:** `BaseDocumentModel`

**Field Definitions:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| event_id | string | ✓ | Event identifier (UUID) |
| published_at | datetime | ✓ | Publication date/time |
| status | string | ✓ | Overall delivery status |
| payload | dict | ✓ | Message payload |
| services | array[ServiceStatus] | ✓ | Service-specific delivery status |

**ServiceStatus Sub-document:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| service_name | string | ✓ | Service name |
| status | string | ✓ | Delivery status (pending/delivered/failed) |
| delivered_at | datetime | - | Delivery date/time |
| error_message | string | - | Error message |

**Indexes:**
- event_id (unique)
- status
- published_at

### 6. CartRestoreLogDocument (Snapshot Audit Trail)

One record per snapshot restore, rejection or finalize divergence (issue #148, extended to the
per-request path in #156). On the carried path the cart does not exist on the server for
stretches of its life. **What was refused, and which generation of the cart the refused terminal
was holding, is recorded nowhere else.**

**Collection Name:** `log_cart_restore`

**Inheritance:** `AbstractDocument`

**Field Definitions:**

| Field Name | Type | Required | Description |
|------------|------|----------|-------------|
| tenant_id | string | ✓ | Tenant identifier (from the authenticated context) |
| store_code | string | ✓ | Store code (same) |
| terminal_no | integer | ✓ | Terminal number (same) |
| cart_id | string | - | Target cart (from the presented snapshot) |
| result | string | ✓ | `restored` / `existing_returned` / `rejected` / `finalize_repeat_diverged` / `finalize_contents_conflict` |
| api_path | string | - | Where it happened. None for the restore endpoint; the operation's path for a per-request rejection |
| reject_reason | string | - | Cart error code on rejection (e.g. 401501); None on success |
| diverged | boolean | - | True when the presented snapshot differs from an existing cart |
| snapshot_issued_at | string | - | Issue time from the envelope |
| snapshot_terminal_no | integer | - | Terminal the envelope names |
| snapshot_kid | string | - | Signing key id — what a rotation is traced by |
| snapshot_schema_version | integer | - | Envelope schema version |
| snapshot_revision | integer | - | Cart revision from the envelope (#165); says which generation was refused |
| event_datetime | string | ✓ | Record time |

**Indexes:**
- cart_id (non-unique)
- event_datetime (non-unique)

No TTL: retention follows the other log collections.

## API Request/Response Schemas

All schemas inherit from `BaseSchemaModel` (some implementations use `BaseSchemmaModel`) and provide automatic conversion from snake_case to camelCase.

### The Mutating-Request Wrapper (issue #156)

On the carried path a mutating request body is **wrapped in the signed snapshot**:

```json
{
  "signedSnapshot": { "schemaVersion": 1, "issuedAt": "...", "kid": "...",
                      "tenantId": "...", "storeCode": "...", "terminalNo": 9,
                      "cartDocument": { ... }, "signature": "..." },
  "payload": <the original request body>
}
```

An ASGI middleware (`middleware/snapshot_envelope.py`) peels `signedSnapshot` off, stashes it on
the request scope, and hands the handler `payload` as the body. **An unwrapped body — a bare
array, object or nothing, with no `signedSnapshot` key — passes straight through**, so a phase 1
client keeps working unchanged. Whether that is permitted at all is what
`CART_REQUEST_SNAPSHOT_MODE` decides.

The signature covers the canonical JSON of every field except `signature` itself, always
computed over the snake_case `model_dump(mode="json")` representation, so the camelCase aliasing
on the wire does not affect verification.

**SnapshotEnvelope:**

| Field Name (JSON) | Type | Required | Description |
|-------------------|------|----------|-------------|
| schemaVersion | integer | ✓ | Envelope schema version |
| issuedAt | string | ✓ | Issue time |
| kid | string | ✓ | Signing key id (rotation) |
| tenantId | string | ✓ | Tenant at issue time |
| storeCode | string | ✓ | Store at issue time |
| terminalNo | integer | ✓ | Terminal at issue time |
| cartDocument | dict | ✓ | The whole cart document, reference masters included |
| signature | string | ✓ | HMAC over all of the above |

### Cart Management Schemas

#### CartCreateRequest
Request to create a new shopping cart.

| Field Name (JSON) | Type | Required | Description |
|-------------------|------|----------|-------------|
| transactionType | integer | - | Transaction type (default: 1 = standard sale) |
| userId | string | - | User identifier |
| userName | string | - | User name |
| carrySnapshot | boolean | - | The client's undertaking to send the snapshot with every later request (#192). Default false |

`carrySnapshot` is declared rather than inferred because creation has nothing to carry yet.
Inferring it would mean writing the cart to the cache on the chance that the client will not
carry — and that copy is what a later snapshot-less request silently continues from, having
missed everything the carried requests did. A client that does not send it means false.

#### CartCreateResponse
Cart creation response.

| Field Name (JSON) | Type | Description |
|-------------------|------|-------------|
| cartId | string | Generated cart ID |
| signedSnapshot | SnapshotEnvelope | Signed snapshot of the freshly created cart (#148). **Present only when `carrySnapshot=true`**; null on the default path |

#### CartDeleteResponse
Cart deletion response.

| Field Name (JSON) | Type | Description |
|-------------------|------|-------------|
| message | string | Deletion result message |

### Item Management Schemas

#### Item
Item information to add to cart.

| Field Name (JSON) | Type | Required | Description |
|-------------------|------|----------|-------------|
| itemCode | string | ✓ | Item code |
| quantity | integer | ✓ | Quantity |
| unitPrice | float | - | Unit price (for override) |

#### ItemQuantityUpdateRequest
Item quantity update request.

| Field Name (JSON) | Type | Required | Description |
|-------------------|------|----------|-------------|
| quantity | integer | ✓ | New quantity |

#### ItemUnitPriceUpdateRequest
Item unit price update request.

| Field Name (JSON) | Type | Required | Description |
|-------------------|------|----------|-------------|
| unitPrice | float | ✓ | New unit price |

### Payment Processing Schemas

#### PaymentRequest
Payment processing request.

| Field Name (JSON) | Type | Required | Description |
|-------------------|------|----------|-------------|
| paymentCode | string | ✓ | Payment method code |
| amount | integer | ✓ | Payment amount (in smallest currency unit) |
| detail | string | - | Payment detail information |
| variantCode | string | - | Variant (sub-code) of the payment method (issue #311) |
| paymentTxnId | string | - | The client's id of this payment on the payment terminal (issue #207) |
| externalPaymentDetail | object | - | The payment terminal's result, as the terminal gave it (issue #207) |

How `variantCode` is read (issue #311):

- **Payment:** a named variant must be an active variant of the method (403018 unknown, 403019 stopped). With none named, a method with one active variant records it, one with several refuses the payment (403020), one with none records no variant. Every payment's variant is decided before any is settled, so one refused variant records none of the request.
- **Void:** summed by method and variant (leaving the variant out means none), the payments must be exactly the sale's tenders, each for what the sale took by it; a tender may be split over lines. Amounts of voids and returns must be above zero.
- **Return:** each payment refunds by a tender of the sale, up to what the sale took by it (403022), or by cash (`01`); any other method is refused (403021). A variant of the sale is taken even if stopped since.

#### Payment terminal results

A client that settled a payment on a payment terminal (a credit card, for example) sends the terminal's result with the payment, the return or the void (issue #207). The receipt then has the slip of that payment. Both fields are optional; without them nothing changes.

`externalPaymentDetail` is an open object. These fields are read, and the others are stored as they came:

| Field | Description |
|-------|-------------|
| status | Must be `Approved` |
| transactionType | `Sale` for a payment; `Refund` or `Void` for a return or a void |
| amountTotal, amount | At least one is required, and each that is given must equal the payment's `amount` |
| trainingMode | `true` is refused |
| physicalTerminalId, transactionDateTime | Terminal number, and date and time of use (ISO 8601) |
| brand, subBrand | What was used, for example `Credit`, `UnionPay` |
| maskedCardNumber | Masked card number |
| paymentMethod | `single`, `installment`, `bonus`, `bonusCombination`, `revolving`, or the text to print |
| paymentDetail | The number of installments comes first, before a comma |
| slipNumber, originalSlipNumber, approvalCode, sequenceNo, transactionNumber | Numbers of the terminal transaction |
| eMoneyTransactionNumber | Printed as the transaction number when there is no `transactionNumber` |
| unionPayNumber, unionPaySendDateTime | UnionPay number, and when it was sent |
| storeName, vendorExtras.phoneNo | Store name and telephone number for the slip |
| receiptGuidanceText | Text printed at the end of the slip |

- **Refused (400, 403008):** the result is empty, over 64,000 bytes, or one of the conditions above does not hold. Nothing of the request is recorded.
- **Card numbers:** mask card numbers and leave out expiry dates and track data before sending a result, `rawResponse` included. The service does not mask what it stores. It prints a whole card number only with its last four digits, and the request log shows no value of a result.
- **`rawResponse`:** the terminal's own answer. It is stored as it came, with the rest of the result, and counts towards the sizes below. Receipts and logs never show it; send what the slip needs in the fields above.
- **Where it goes:** the result is part of the transaction, so the services that receive transactions (report, journal, stock) receive it too, and the cart's answers give it back.
- **Sending a payment again:** a payment with a `paymentTxnId` that is in the cart already is not recorded again, and the cart is answered as it is. The same id with a different payment is refused (409, 403009). In one return or void, an id can be given once.
- **Size:** a result or an id that would make the cart too large for the client to send back is refused as an added item is (401516).

What is printed:

- With the brand `Credit` or `UnionPay`, the slip has the fields above that the result has. With any other brand, electronic money among them, it has only what they all share: brand, amount, date and time, transaction number, and the last four digits of the number. What one brand needs beyond that belongs in a receipt plugin of your own.
- A sale and a return print a slip for each payment with a result, after the receipt and on the same sheet, and the journal has it too. A void and a cancelled cart print none.
- With the setting `RECEIPT_STORE_COPY_ENABLED` at `true`, those transactions have a second document in `receipts`, of type `merchant`, with the store's copy of every slip. The default is `false`. Set it in the settings master (for a tenant, a store or a terminal) or as an environment variable of cart.

### Transaction Representation Schemas

#### Cart (Response)
Complete cart information response.

| Field Name (JSON) | Type | Description |
|-------------------|------|-------------|
| cartId | string | Cart ID |
| cartStatus | string | Cart status |
| subtotalAmount | float | Subtotal amount |
| totalAmount | float | Total after all discounts, excluding external tax |
| totalAmountWithTax | float | `totalAmount` plus external tax |
| balanceAmount | float | Balance amount |
| lineItems | array[TranLineItem] | Line items |
| payments | array[TranPayment] | Payment information |
| taxes | array[TranTax] | Tax information |

#### Tran (Response)
Transaction information response.

| Field Name (JSON) | Type | Description |
|-------------------|------|-------------|
| transactionNo | integer | Transaction number |
| businessDate | string | Business date |
| totalAmount | float | Total after all discounts, excluding external tax (same meaning as on Cart) |
| totalAmountWithTax | float | `totalAmount` plus external tax |
| lineItems | array[TranLineItem] | Line items |
| payments | array[TranPayment] | Payment information |
| taxes | array[TranTax] | Tax information |

### Delivery Status Management Schemas

#### DeliveryStatusUpdateRequest
Delivery status update request.

| Field Name (JSON) | Type | Required | Description |
|-------------------|------|----------|-------------|
| eventId | string | ✓ | Event ID |
| service | string | ✓ | Service name |
| status | string | ✓ | Delivery status |
| message | string | - | Message |

#### DeliveryStatusUpdateResponse
Delivery status update response.

| Field Name (JSON) | Type | Description |
|-------------------|------|-------------|
| eventId | string | Event ID |
| service | string | Service name |
| status | string | Delivery status |
| success | boolean | Update success flag |

## State Machine Pattern

### Cart States and Transitions

**Cart States:**
1. **Initial** - Initial state
2. **Idle** - Idle state (empty cart)
3. **EnteringItem** - Item entry in progress
4. **Paying** - Payment processing
5. **Completed** - Completed (final state)
6. **Cancelled** - Cancelled (final state)

**Valid Transitions:**
- Initial → Idle
- Idle → EnteringItem (when adding items)
- Idle → Cancelled
- EnteringItem → Paying (when starting payment)
- EnteringItem → Cancelled
- Paying → EnteringItem (when resuming item entry)
- Paying → Completed (when payment completed)

## Dual Storage Strategy

> **Since phase 2 (issue #156):** the client holds the cart as a signed snapshot and carries it on every mutating request, so **server-side storage is no longer the authority**. A request that carries a snapshot reads neither the State Store nor MongoDB. The dual storage below remains for the legacy path, where no snapshot is carried (DUAL mode). See [Client-Carried Cart](./client-carried-cart.md).

### Primary Storage: Dapr State Store
- **Purpose:** High-speed access for active carts (when no snapshot is carried)
- **Implementation:** Key-value store via Redis (component `cartstore`)
- **TTL:** `CACHE_CART_TTL_SECONDS` (default 36000 seconds)

### Secondary Storage: MongoDB
- **Purpose:** Where carts are created while Redis is failing (collection `cache_cart`)
- **Implementation:** Complete document storage
- **Synchronization:** none — a cart is in one store or the other, never both
- **TTL:** a `created_at` TTL index, aligned with the State Store's

### Where a cache-path cart lives

A cart that is not carried lives in **exactly one** store, chosen when it is
created and recorded in `cache_store`:

| When the cart is created | `cache_store` | Where it is written and read |
|---|---|---|
| Redis answers (normal) | `redis` | the State Store only |
| The cart-store breaker is open, or Redis fails on this first write | `mongodb` | `cache_cart` only |

- **A cart never moves.** A `redis` cart whose write fails, after short retries, is
  answered `503` (`401004`) and keeps its previous version in Redis; it is not
  copied to MongoDB. A `mongodb` cart stays in MongoDB until it is finished, even
  after Redis recovers.
- **Reading**: the State Store first; a cart that is not there is looked up in
  `cache_cart`. While the breaker is open the State Store is skipped. A cart in
  neither store is `404`, unless Redis could not be asked, which is `503`: the cart
  may well be there.
- **Why**: a cart in two stores can be read from the one holding the older copy -
  after Redis recovers, by any replica - and the lines or payments written since
  are silently lost. With one store per cart there is no older copy to read.
- **What it costs**: a cache-path transaction in progress when Redis fails cannot
  continue until Redis is back; the sale continues in a new cart, which is created
  in MongoDB. Carried carts are not affected.
- **The breaker** is process-wide: 3 consecutive failures open it, and after 60
  seconds one request probes Redis. Replicas each have their own, which is safe
  because it only decides where new carts are created.
- Finished carts are removed from both stores.

### A carried cart is written to neither (issue #192)

A cart created with `carrySnapshot=true` is **never written to the cache or to MongoDB**, because
one cart travelling both paths loses its contents silently. A cache copy left at creation is what
a later snapshot-less request would continue from, dropping everything the carried requests did.
Writing nothing means such a request is refused by "no cart found" alone.

## Plugin Architecture

### Payment Plugins (/services/strategies/payments/)
- Cash payment: Processing including change calculation
- Cashless payment: Card and electronic money processing
- Custom payment: Extensible payment methods

The built-in plugins (cash, cashless, others) settle a payment by the payment master: a deposit above the balance (`can_deposit_over`), change (`can_change`) and the limit (`limit_amount`). A custom plugin gets the same by calling `settle_payment_async()` from its `pay()`. A return checks `can_refund` and `limit_amount` of each method it refunds by; a void does not, since it reverses the original payments as they were. Change given for a payment other than cash (`01`) is paid out in cash too: it is the line's `deposit_amount - amount`, the receipt prints what was tendered and the change (お釣り（現金）), and report takes it off the expected cash. A void, and a return that refunds such a method in full, bring this change back (the `change_amount` of the void or return). A return refunded in cash, or in part, does not. See the payment master in the master-data model specification.

### Promotion Plugins
- JSON-based configuration
- Multiple promotions can be combined
- A promotion that fails does not stop the sale. Everything the plugin had changed is undone, so its discount is never left on some of the lines only, and the response names it in `promotionFailures` (`promotionType`, and `promotionCode` when one promotion alone failed). The list is rebuilt whenever the totals are calculated and is empty when nothing failed; the register should show it to the clerk (issue #408)
- Custom discount logic implementation possible

## Event-Driven Communication

### Published Topics

#### tranlog_report
Event published when transaction is completed. Subscribed by report and journal services.

#### cashlog_report
Event published during cash in/out operations.

#### opencloselog_report
Event published during terminal open/close operations.

## Multi-Tenant Implementation

1. **Database Isolation:** Tenant-specific databases in `db_cart_{tenant_id}` format
2. **Authentication Integration:** Obtain tenant_id from JWT tokens
3. **Access Control:** Tenant validation for all operations

## Configuration Parameters

### CartSettings (settings_cart.py)

| Parameter Name | Type | Default Value | Description |
|------------|------|------------|-------------|
| UNDELIVERED_CHECK_INTERVAL_IN_MINUTES | integer | 5 | Undelivered check interval (minutes) |
| UNDELIVERED_CHECK_PERIOD_IN_HOURS | integer | 24 | Undelivered check period (hours) |
| UNDELIVERED_CHECK_FAILED_PERIOD_IN_MINUTES | integer | 15 | Failure determination period (minutes) |
| DEBUG | string | "false" | Debug mode |
| DEBUG_PORT | integer | 5678 | Debug port |

**Signed cart snapshot (issues #148 / #156):**

| Parameter Name | Type | Default Value | Description |
|------------|------|------------|-------------|
| SNAPSHOT_HMAC_KEYS | string | "" (**required**) | `kid:base64key` CSV; the first entry signs, the rest are previous generations accepted for verification only (rotation grace) |
| SNAPSHOT_ALLOW_INSECURE_KEY | boolean | false | Allow starting with the key published in this repository (local development only) |
| CART_REQUEST_SNAPSHOT_MODE | string | "DUAL" | `DUAL` = accept snapshot-less requests; `REQUIRED` = mutating requests must carry one |
| MAX_REQUEST_BODY_BYTES | integer | 4194304 (4 MiB) | Ceiling on the request body, compressed or not. This is the knob to raise when a carried snapshot is refused with 413 |
| REQUEST_DECOMPRESS_MAX_BYTES | integer | None | **Deprecated** alias for `MAX_REQUEST_BODY_BYTES` (#195); kept so a deployment that set the old name is honoured rather than silently ignored |

`SNAPSHOT_HMAC_KEYS` is required: the service **refuses to start** without a usable key (#192). A
cart the client carries exists nowhere else, so a service that cannot sign cannot hand one back —
it would take the cart with it. Running degraded was survivable only while the server-side cache
was the authority.

**Master-data cache (issue #072):**

| Parameter Name | Type | Default Value | Description |
|------------|------|------------|-------------|
| MASTER_DATA_CACHE_ENABLED | boolean | true | Global switch; false bypasses the cache and always fetches |
| MASTER_DATA_CACHE_STATE_STORE | string | "masterstore" | Dapr state-store component name |
| MASTER_DATA_CACHE_TTL_SECONDS | integer | 300 | Fallback TTL when a namespace-specific one is not set |
| ITEM_MASTER_CACHE_TTL_SECONDS | integer | 300 | Item master cache TTL (seconds) |
| PAYMENT_MASTER_CACHE_TTL_SECONDS | integer | 600 | Payment master cache TTL (seconds) |
| PROMOTION_MASTER_CACHE_TTL_SECONDS | integer | 60 | Promotion master cache TTL (seconds) |
| SETTINGS_MASTER_CACHE_TTL_SECONDS | integer | 600 | Settings master cache TTL (seconds) |
| TAX_MASTER_CACHE_TTL_SECONDS | integer | 3600 | Tax master cache TTL (seconds) |

**Talking to master-data:**

| Parameter Name | Type | Default Value | Description |
|------------|------|------------|-------------|
| USE_GRPC | boolean | false | Use gRPC for item detail retrieval |
| GRPC_TIMEOUT | float | 5.0 | gRPC request timeout (seconds) |
| MASTER_DATA_GRPC_URL | string | "master-data:50051" | gRPC server URL |
| MASTER_DATA_GRPC_APP_ID | string | "" | Dapr app-id of master-data's gRPC sidecar. Empty connects directly to MASTER_DATA_GRPC_URL; set, the call goes through the local Dapr sidecar |
| DAPR_GRPC_PORT | integer | 50001 | Local Dapr sidecar gRPC API port, used only with MASTER_DATA_GRPC_APP_ID |

The gRPC response carries the price with its decimals in `exact_price`. Its older `price` is an integer and stays for clients that do not read `exact_price`; cart uses it only when master-data does not send `exact_price` (issue #412).

The gRPC call carries the terminal's credential as metadata, as the REST call carries it in headers: `authorization: Bearer <terminal JWT>`, or `x-api-key` with `terminal-id` for a terminal without a JWT. master-data answers `UNAUTHENTICATED` without a valid credential, and `PERMISSION_DENIED` when the request names a tenant or store other than the credential's (issue #134). The port is not published to the host; cart reaches it over the compose network. In-store deployments stay direct, so a sidecar outage cannot stop a sale; `services/docker-compose.grpc-invoke.yaml` is an opt-in overlay that routes the call through Dapr, for deployments that route service calls through it.