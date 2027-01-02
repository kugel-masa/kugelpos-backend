# Report Service Model Specification

## Overview

This document provides the data model specifications for the Report service, including MongoDB collection structures, schema definitions, and data flows.

## Database Design

### Database Name
- `{tenant_id}_report` (e.g., `tenant001_report`)

### Collection List

| Collection Name | Purpose | Main Data |
|---------------|------|------------|
| report_transactions | Transaction log storage | Transaction data from Cart |
| report_cashinout | Cash in/out log storage | Cash operation data from Terminal |
| report_open_close | Open/close log storage | Open/close data from Terminal |
| report_daily_info | Daily information storage | Metadata for daily aggregation |
| report_aggregate_data | Aggregated data storage | Generated report data |

## Detailed Schema Definitions

### 1. report_transactions Collection

Collection storing transaction logs. Converts BaseTransaction to TransactionLogModel for storage.

```json
{
  "_id": "ObjectId",
  "tenant_id": "string",
  "store_code": "string",
  "store_name": "string",
  "terminal_no": "integer",
  "tran_id": "string",
  "tran_seq": "integer",
  "business_date": "string (YYYYMMDD)",
  "business_counter": "integer",
  "open_counter": "integer",
  "transaction_type": "string (purchase/refund/exchange/void)",
  "transaction_time": "datetime",
  "void_flag": "boolean",
  "items": [
    {
      "item_id": "string",
      "item_name": "string",
      "quantity": "integer",
      "unit_price": "decimal",
      "amount": "decimal",
      "discount_amount": "decimal",
      "tax_info": {
        "tax_code": "string",
        "tax_type": "string",
        "tax_name": "string",
        "target_amount": "decimal",
        "tax_amount": "decimal"
      }
    }
  ],
  "transaction_discount": "decimal",
  "item_total": "decimal",
  "excluded_tax_total": "decimal",
  "included_tax_total": "decimal",
  "tax_total": "decimal",
  "discount_total": "decimal",
  "total_amount": "decimal",
  "payments": [
    {
      "payment_code": "string",
      "payment_name": "string",
      "amount": "decimal",
      "change_amount": "decimal",
      "variant_code": "string | null",
      "builtin_description": "string | null"
    }
  ],
  "tax_aggregation": [
    {
      "tax_code": "string",
      "tax_type": "string",
      "tax_name": "string",
      "item_count": "integer",
      "target_amount": "decimal",
      "tax_amount": "decimal"
    }
  ],
  "staff_id": "string",
  "customer_id": "string",
  "event_id": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

### 2. report_cashinout Collection

Collection storing cash in/out logs.

```json
{
  "_id": "ObjectId",
  "tenant_id": "string",
  "store_code": "string",
  "store_name": "string",
  "terminal_no": "integer",
  "cashinout_id": "string",
  "business_date": "string (YYYYMMDD)",
  "business_counter": "integer",
  "open_counter": "integer",
  "operation_type": "string (cash_in/cash_out)",
  "operation_time": "datetime",
  "amount": "decimal",
  "reason": "string",
  "staff_id": "string",
  "comment": "string",
  "event_id": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

### 3. report_open_close Collection

Collection storing open/close logs.

```json
{
  "_id": "ObjectId",
  "tenant_id": "string",
  "store_code": "string",
  "store_name": "string",
  "terminal_no": "integer",
  "business_date": "string (YYYYMMDD)",
  "business_counter": "integer",
  "open_counter": "integer",
  "operation_type": "string (open/close)",
  "operation_time": "datetime",
  "cash_amount": "decimal",
  "staff_id": "string",
  "open_time": "datetime (close operations only)",
  "close_time": "datetime (close operations only)",
  "event_id": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

### 4. report_daily_info Collection

Collection storing daily information. Manages terminal-specific status.

```json
{
  "_id": "ObjectId",
  "tenant_id": "string",
  "store_code": "string",
  "business_date": "string (YYYYMMDD)",
  "terminal_info": [
    {
      "terminal_no": "integer",
      "is_closed": "boolean",
      "close_time": "datetime",
      "transaction_count": "integer",
      "cashinout_count": "integer",
      "last_open_counter": "integer",
      "last_business_counter": "integer"
    }
  ],
  "all_terminals_closed": "boolean",
  "daily_report_generated": "boolean",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

### 5. report_aggregate_data Collection

Generic collection storing aggregated data. Stores both flash and daily reports.

```json
{
  "_id": "ObjectId",
  "tenant_id": "string",
  "store_code": "string",
  "store_name": "string",
  "terminal_no": "integer (null for store total)",
  "business_date": "string (YYYYMMDD)",
  "business_counter": "integer",
  "open_counter": "integer (flash only)",
  "report_scope": "string (flash/daily)",
  "report_type": "string (sales/category/item)",
  "report_data": {
    "sales_gross": {
      "item_count": "integer",
      "transaction_count": "integer",
      "total_amount": "decimal"
    },
    "sales_net": {
      "item_count": "integer",
      "transaction_count": "integer",
      "total_amount": "decimal"
    },
    "discount_for_lineitems": {
      "item_count": "integer",
      "transaction_count": "integer",
      "total_amount": "decimal"
    },
    "discount_for_subtotal": {
      "item_count": "integer",
      "transaction_count": "integer",
      "total_amount": "decimal"
    },
    "returns": {
      "item_count": "integer",
      "transaction_count": "integer",
      "total_amount": "decimal"
    },
    "taxes": [
      {
        "tax_code": "string",
        "tax_type": "string",
        "tax_name": "string",
        "item_count": "integer",
        "target_amount": "decimal",
        "tax_amount": "decimal"
      }
    ],
    "payments": [
      {
        "payment_code": "string",
        "payment_name": "string",
        "transaction_count": "integer",
        "total_amount": "decimal",
        "variants": [
          {
            "variant_code": "string | null",
            "variant_name": "string",
            "amount": "decimal",
            "count": "integer"
          }
        ]
      }
    ],
    "cash": {
      "cash_in_count": "integer",
      "cash_in_amount": "decimal",
      "cash_out_count": "integer",
      "cash_out_amount": "decimal",
      "net_cash_movement": "decimal"
    },
    "receipt_text": "string",
    "journal_text": "string"
  },
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

API responses also carry `receipts`, made from `receipt_text`
([Documents to Print](../commons/common-function-spec.md#documents-to-print-receipt_documentpy)).

## Index Definitions

### report_transactions
- Compound index: `tenant_id + store_code + terminal_no + business_date + tran_id` (unique)
- Compound index: `tenant_id + store_code + business_date + open_counter`
- Single index: `event_id` (unique)
- Single index: `created_at`

### report_cashinout
- Compound index: `tenant_id + store_code + terminal_no + business_date`
- Compound index: `tenant_id + store_code + business_date + open_counter`
- Single index: `event_id` (unique)
- Single index: `created_at`

### report_open_close
- Compound index: `tenant_id + store_code + terminal_no + business_date + operation_type`
- Compound index: `tenant_id + store_code + business_date + open_counter`
- Single index: `event_id` (unique)
- Single index: `created_at`

### report_daily_info
- Compound index: `tenant_id + store_code + business_date` (unique)
- Single index: `all_terminals_closed`

### report_aggregate_data
- Compound index: `tenant_id + store_code + terminal_no + business_date + report_scope + report_type`
- Compound index: `tenant_id + store_code + business_date + open_counter + report_scope + report_type`

## Data Flow

### Event-Driven Data Flow

1. **Transaction Log Processing**
   - Topic: `tranlog_report`
   - Source: Cart service
   - Processing flow:
     1. Receive BaseTransaction
     2. Duplicate check by event_id (using Dapr state store)
     3. Convert to TransactionLogModel
     4. Save to report_transactions
     5. Update aggregated data

2. **Cash In/Out Log Processing**
   - Topic: `cashlog_report`
   - Source: Terminal service
   - Processing flow:
     1. Receive BaseCashInOut
     2. Duplicate check by event_id
     3. Convert to CashInOutLogModel
     4. Save to report_cashinout
     5. Update cash movement aggregation

3. **Open/Close Log Processing**
   - Topic: `opencloselog_report`
   - Source: Terminal service
   - Processing flow:
     1. Receive BaseOpenClose
     2. Duplicate check by event_id
     3. Convert to OpenCloseLogModel
     4. Save to report_open_close
     5. Update report_daily_info

### Report Generation Flow

1. **Flash Report**
   - Real-time aggregation of event data
   - Generated per terminal or store-wide
   - Saved to report_aggregate_data (report_scope="flash")

2. **Daily Report**
   - Generated after confirming all terminals are closed
   - State management via report_daily_info
   - Data validation (log count consistency check)
   - Saved to report_aggregate_data (report_scope="daily")

## Plugin Architecture

### Report Plugin Interface
```python
class IReportPlugin(ABC):
    async def generate_report(
        self,
        store_code: str,
        terminal_no: int,
        business_counter: int,
        business_date: str,
        open_counter: int,
        report_scope: str,
        report_type: str,
        limit: int,
        page: int,
        sort: list[tuple[str, int]],
        business_date_from: str = None,
        business_date_to: str = None,
        **kwargs,
    ) -> dict[str, any]

    # Optional capabilities
    def merge(self, reports: list[dict]) -> Any
    def from_saved(self, report: dict) -> Any
```

`generate_report` is the only method a plugin must implement. It must accept keyword arguments beyond its parameters and may ignore the ones it does not support. `merge` (build one report out of several terminals' stored daily reports) and `from_saved` (turn a stored daily report back into the report document) are optional and raise `NotImplementedError` unless the plugin implements them.

### Implemented Plugins
Configured in `app/services/plugins/plugins.json`:
- **SalesReportMaker**: Sales report
- **CategoryReportMaker**: Category report
- **ItemReportMaker**: Item report
- **PaymentReportMaker**: Payment report
- **PromotionReportMaker**: Promotion report

## Special Notes

1. **Idempotency**: Duplicate prevention by event_id and processed event management via Dapr state store
2. **Multi-tenancy**: Complete isolation with tenant ID included in database name
3. **Performance**: Appropriate indexes and caching of aggregated data
4. **Extensibility**: Addition of new report types via plugin architecture
5. **Circuit Breaker**: External communication failure handling via DaprClientHelper
6. **Data Integrity**: Strict data validation before daily report generation

## Payments by Variant (issue #311)

A payment line in the transaction log may carry `variant_code` (the payment
method's variant, or sub-code) and `builtin_description` (the payment method's
name at the time of the sale; `description` then holds the variant's name).

- **Sales report:** payments are summed by payment method; each row carries
  `variants`, its breakdown by variant (code order, the line without a variant
  last). The row is named from `builtin_description`, falling back to the line's
  description for lines recorded before variants, and both names are taken from
  the newest sale in the period. `count` is the number of payment lines, so the
  breakdown sums to the row.
- **Payment report:** each `payment_summary` row carries `variants` too. Counts are
  of transactions, as in the row, so a transaction that used two variants of one
  method counts under both and the breakdown's counts may exceed the row's.
  Names come from the current payment master (every page of it), falling back to
  the newest line's name.
- Transaction types keep their sign in the breakdown (returns and voids subtract).
- The printed receipts are unchanged.

## Transaction Counts in the Item, Category and Promotion Reports (issue #388)

The item, category and promotion reports count transactions the way the sales
report does, with the same rules in all three:

1. **Sales count** = sales (101) - voided sales (201)
2. **Return count** = returns (102) - voided returns (202)
3. **Net count** = sales count - return count
4. The unit is a transaction, not a line: a transaction counts once in a row,
   however many of its lines fall in that row.
5. A transaction is its stored document (`_id`), as in the payment report:
   `transaction_no` restarts at every open and repeats across terminals.
6. Totals (the report total, and the category total in the item report) count
   each transaction once. They are not the sum of the rows and can be smaller:
   a sale with items in two categories is one transaction in the report total.
7. A net count can be negative, for example on the day an item sold earlier is
   returned. It is not clamped to 0.

Cancelled lines and cancelled transactions are not counted, as they are left
out of the quantities and amounts.

| Level | Net count | Sales count | Return count |
|---|---|---|---|
| Row (item, category, promotion) | `transaction_count` | `sales_transaction_count` | `return_transaction_count` |
| Category total (item report) | `category_total_transaction_count` | `category_total_sales_transaction_count` | `category_total_return_transaction_count` |
| Report total | `total_transaction_count` | `total_sales_transaction_count` | `total_return_transaction_count` |

The API answers them in camelCase (`transactionCount`, `salesTransactionCount`,
`returnTransactionCount`, `categoryTotalSalesTransactionCount`,
`totalSalesTransactionCount`, ...).

- A total covers the same rows as the other totals in the same response: a
  page of the category or promotion report counts the transactions of the rows
  on that page.
- Daily reports are the settled sessions' saved reports, added up. A
  transaction belongs to one session, so the session counts add up.
- A daily report saved before these counts keeps the figures it was saved with.
  Its sales and return counts are null, and so are those of a merged report or
  a period that includes it (rows and totals alike), rather than 0.
- `transaction_count` is still added up in such a merged report or period, so
  it mixes the old count (lines, voids and returns added) of the saved daily
  report with the new net count of the others.
- Quantities and amounts are unchanged, and so are the printed item and
  category reports, which show no counts.

Example: one terminal, one day; rice balls and bread in Food, tea in Drinks, a
promotion on rice balls. Sale 1: rice ball x2, tea x1, rice ball x1 (another
line); sale 2: bread x1, tea x1; sale 3: rice ball x1; 4: return of 3; sale 5:
tea x1; 6: void of 5.

| Report | Row | Sales | Returns | Net |
|---|---|---|---|---|
| Item | Rice ball | 2 | 1 | 1 |
| Item | Tea | 2 | 0 | 2 |
| Item | Bread | 1 | 0 | 1 |
| Item | Report total | 3 | 1 | 2 |
| Category | Food | 3 | 1 | 2 |
| Category | Drinks | 2 | 0 | 2 |
| Category | Report total | 3 | 1 | 2 |
| Promotion | Rice ball promotion | 2 | 1 | 1 |
