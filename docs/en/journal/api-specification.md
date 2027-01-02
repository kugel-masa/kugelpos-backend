# Journal Service API Specification

## Overview

Stores and manages electronic journal and transaction logs.

## Service Information

- **Port**: 8005
- **Framework**: FastAPI
- **Database**: MongoDB (PyMongo async API)

## Base URL

- Local Environment: `http://localhost:8005`
- Production Environment: `https://journal.{domain}`

## Authentication

The following authentication methods are supported:

### API Key Authentication
- Header: `X-API-Key: {api_key}`
- Usage: API calls from terminals

### JWT Token Authentication
- Header: `Authorization: Bearer {token}`
- Usage: System operations by administrators

## Common Response Format

```json
{
  "success": true,
  "code": 200,
  "message": "Operation completed successfully",
  "data": {
    "...": "..."
  },
  "operation": "operation_name"
}
```

## API Endpoints

### System

### 1. Root

**GET** `/`

Root endpoint that returns a welcome message.
Useful for health checks and API verification.

**Response:**

### 2. Health Check

**GET** `/health`

Health check endpoint for monitoring service health.

**Response:**

**Response Example:**
```json
{
  "status": "healthy",
  "timestamp": "string",
  "service": "string",
  "version": "string",
  "checks": {}
}
```

### Tenant

### 3. Create Tenant

**POST** `/api/v1/tenants`

Setup the database for the tenant. This will create the required collections and indexes.

**Query Parameters:**

| Parameter | Type | Required | Default | Description |
|------------|------|------|------------|------|
| `is_terminal_service` | string | No | False | - |

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `tenantId` | string | Yes | - |

**Request Example:**
```json
{
  "tenantId": "string"
}
```

**Response:**

**Response Example:**
```json
{
  "success": true,
  "code": 200,
  "message": "string",
  "userError": {
    "code": "string",
    "message": "string"
  },
  "data": {},
  "metadata": {
    "total": 0,
    "page": 0,
    "limit": 0,
    "sort": "string",
    "filter": {}
  },
  "operation": "string"
}
```

### Store

### 4. Get Journals

**GET** `/api/v1/tenants/{tenant_id}/stores/{store_code}/journals`

Retrieve journal entries with various filtering options.

This endpoint provides a flexible search interface for journal entries, allowing
filtering by terminal, transaction type, date ranges, receipt numbers, and keywords.
Results can be paginated and sorted.

generate_date_time_from and generate_date_time_to take YYYYMMDDTHHMMSS (for example
20261225T101530) or ISO 8601 with a time (for example 2026-12-25T10:15:30,
2026-12-25T10:15:30.123+09:00 or 2026-12-25T01:15:30Z); write '+' in a query as %2B.
A value without an offset is in the application's time zone. Journals are selected by
the point in time they were generated, whatever offset it was stored with. The range
applies when both are given; to includes the whole second it names. A value that
cannot be parsed, or a from later than the to, is refused with 400 (code 410006).

Authentication is required via token or API key. The tenant ID in the path must match
the one in the security credentials.

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |

**Query Parameters:**

| Parameter | Type | Required | Default | Description |
|------------|------|------|------------|------|
| `terminals` | array | No | - | - |
| `transaction_types` | array | No | - | Transaction type NormalSales->101, Norma |
| `business_date_from` | string | No | - | YYYYMMDD |
| `business_date_to` | string | No | - | YYYYMMDD |
| `generate_date_time_from` | string | No | - | YYYYMMDDTHHMMSS or ISO 8601 |
| `generate_date_time_to` | string | No | - | YYYYMMDDTHHMMSS or ISO 8601 |
| `receipt_no_from` | integer | No | - | - |
| `receipt_no_to` | integer | No | - | - |
| `keywords` | array | No | - | Search keywords. A journal matches if it |
| `limit` | integer | No | 100 | Records per page, 1 to 1000 |
| `page` | integer | No | 1 | Page number, from 1 |
| `terminal_id` | string | No | - | terminal_id should be provided by query  |
| `is_terminal_service` | string | No | False | - |
| `sort` | string | No | - | ?sort=field1:1,field2:-1 (1 asc/-1 desc) |

**Response:**

**data Field:** `array[JournalResponse]`

| Field | Type | Required | Description |
|------------|------|------|------|
| `tenantId` | string | Yes | tenant id |
| `storeCode` | string | Yes | store code |
| `terminalNo` | integer | Yes | terminal no |
| `journalSeqNo` | integer | No | delete in future |
| `transactionNo` | integer | No | transaction_no |
| `transactionType` | integer | Yes | transaction type |
| `businessDate` | string | Yes | business date |
| `openCounter` | integer | Yes | open counter |
| `businessCounter` | integer | Yes | business counter |
| `generateDateTime` | string | Yes | generate date time |
| `receiptNo` | integer | No | receipt no |
| `amount` | number | No | total_amount_with_tax |
| `quantity` | integer | No | total_quantity |
| `staffId` | string | No | staff id |
| `userId` | string | No | user id |
| `content` | string | No | delete in future |
| `journalText` | string | Yes | journal text |
| `receiptText` | string | Yes | receipt text |
| `receipts` | array[ReceiptDocumentSchema] | No | Documents to print, the customer's first |

**Response Example:**
```json
{
  "success": true,
  "code": 200,
  "message": "string",
  "userError": {
    "code": "string",
    "message": "string"
  },
  "data": [
    {
      "tenantId": "string",
      "storeCode": "string",
      "terminalNo": 0,
      "journalSeqNo": -1,
      "transactionNo": 0,
      "transactionType": 0,
      "businessDate": "string",
      "openCounter": 0,
      "businessCounter": 0,
      "generateDateTime": "string"
    }
  ],
  "metadata": {
    "total": 0,
    "page": 0,
    "limit": 0,
    "sort": "string",
    "filter": {}
  },
  "operation": "string"
}
```

### 5. Receive Journals

**POST** `/api/v1/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/journals`

Create a new journal entry.

This endpoint allows terminals to submit journal entries for storage and later retrieval.
Journal entries represent receipts, cash operations, and other terminal activities.

Authentication is required via token or API key. The tenant ID in the path must match
the one in the security credentials.

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |
| `terminal_no` | string | Yes | - |

**Query Parameters:**

| Parameter | Type | Required | Default | Description |
|------------|------|------|------------|------|
| `terminal_id` | string | No | - | terminal_id should be provided by query  |
| `is_terminal_service` | string | No | False | - |

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `tenantId` | string | Yes | tenant id |
| `storeCode` | string | Yes | store code |
| `terminalNo` | integer | Yes | terminal no |
| `journalSeqNo` | integer | No | delete in future |
| `transactionNo` | integer | No | transaction_no |
| `transactionType` | integer | Yes | transaction type |
| `businessDate` | string | Yes | business date |
| `openCounter` | integer | Yes | open counter |
| `businessCounter` | integer | Yes | business counter |
| `generateDateTime` | string | Yes | generate date time |
| `receiptNo` | integer | No | receipt no |
| `amount` | number | No | total_amount_with_tax |
| `quantity` | integer | No | total_quantity |
| `staffId` | string | No | staff id |
| `userId` | string | No | user id |
| `content` | string | No | delete in future |
| `journalText` | string | Yes | journal text |
| `receiptText` | string | Yes | receipt text |

**Request Example:**
```json
{
  "tenantId": "string",
  "storeCode": "string",
  "terminalNo": 0,
  "journalSeqNo": -1,
  "transactionNo": 0,
  "transactionType": 0,
  "businessDate": "string",
  "openCounter": 0,
  "businessCounter": 0,
  "generateDateTime": "string"
}
```

**Response:**

**Response Example:**
```json
{
  "success": true,
  "code": 200,
  "message": "string",
  "userError": {
    "code": "string",
    "message": "string"
  },
  "data": {},
  "metadata": {
    "total": 0,
    "page": 0,
    "limit": 0,
    "sort": "string",
    "filter": {}
  },
  "operation": "string"
}
```

### Transaction

### 6. Receive Transactions

**POST** `/api/v1/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/transactions`

Direct API endpoint for receiving transaction data.

This endpoint can be used as an alternative to the Dapr pub/sub mechanism
when direct REST API calls are preferred. It requires authentication via
token or API key.

The function validates the tenant ID from the security credentials,
processes the transaction data, and generates the corresponding journal entries.

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |
| `terminal_no` | string | Yes | - |

**Query Parameters:**

| Parameter | Type | Required | Default | Description |
|------------|------|------|------------|------|
| `terminal_id` | string | No | - | terminal_id should be provided by query  |
| `is_terminal_service` | string | No | False | - |

**Request Body:**

**Response:**

**data Field:** `TranResponse`

| Field | Type | Required | Description |
|------------|------|------|------|
| `tenantId` | string | Yes | - |
| `storeCode` | string | Yes | - |
| `terminalNo` | integer | Yes | - |
| `transactionNo` | integer | Yes | - |

**Response Example:**
```json
{
  "success": true,
  "code": 200,
  "message": "string",
  "userError": {
    "code": "string",
    "message": "string"
  },
  "data": {
    "tenantId": "string",
    "storeCode": "string",
    "terminalNo": 0,
    "transactionNo": 0
  },
  "metadata": {
    "total": 0,
    "page": 0,
    "limit": 0,
    "sort": "string",
    "filter": {}
  },
  "operation": "string"
}
```

### Event Processing

### 7. Handle Cashlog

**POST** `/api/v1/cashlog`

Handle cash in/out logs received via Dapr pub/sub.

This endpoint is called by Dapr when a cash log message is published
to the 'topic-cashlog' topic. It processes the cash movement data and
generates the corresponding journal entries.

Cash logs represent non-sales cash movements like float, paid-ins, and payouts.

**Response:**

### 8. Handle Opencloselog

**POST** `/api/v1/opencloselog`

Handle terminal open/close logs received via Dapr pub/sub.

This endpoint is called by Dapr when an open/close log message is published
to the 'topic-opencloselog' topic. It processes the terminal session data
and generates the corresponding journal entries.

These logs mark the beginning and end of a terminal's business session
and include details like starting cash, ending cash, and reconciliation.

**Response:**

### 9. Handle Tranlog

**POST** `/api/v1/tranlog`

Handle transaction logs received via Dapr pub/sub.

This endpoint is called by Dapr when a transaction log message is published
to the 'topic-tranlog' topic. It processes the transaction data and generates
the corresponding journal entries.

The journal service uses this data to create human-readable receipt text
and maintains a searchable record of all transactions.

**Response:**

### Dead Letters

### 10. List dead letters

**GET** `/api/v1/tenants/{tenant_id}/dead-letters`

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |

**Query Parameters:**

| Parameter | Type | Required | Default | Description |
|------------|------|------|------------|------|
| `state` | string | No | pending | pending / replaying / replayed / discard |
| `topic` | string | No | - | - |
| `notified` | string | No | - | - |
| `dead_from` | string | No | - | - |
| `dead_to` | string | No | - | - |
| `limit` | integer | No | 50 | - |
| `page` | integer | No | 1 | - |

**Response:**

**data Field:** `array[DeadLetterSchema]`

| Field | Type | Required | Description |
|------------|------|------|------|
| `id` | string | Yes | - |
| `service` | string | No | - |
| `topic` | string | No | - |
| `eventId` | string | Yes | - |
| `state` | string | Yes | - |
| `summary` | DeadLetterSummarySchema | No | - |
| `lastError` | string | No | - |
| `failureCount` | integer | No | - |
| `deadCount` | integer | No | - |
| `firstDeadAt` | string | No | - |
| `lastDeadAt` | string | No | - |
| `notifiedAt` | string | No | - |
| `resolvedAt` | string | No | - |
| `resolvedBy` | string | No | - |
| `resolutionNote` | string | No | - |

**Response Example:**
```json
{
  "success": true,
  "code": 200,
  "message": "string",
  "userError": {
    "code": "string",
    "message": "string"
  },
  "data": [
    {
      "id": "string",
      "service": "string",
      "topic": "string",
      "eventId": "string",
      "state": "string",
      "summary": {
        "storeCode": "string",
        "terminalNo": "string",
        "transactionNo": "string",
        "businessDate": "string",
        "businessCounter": "string"
      },
      "lastError": "string",
      "failureCount": 0,
      "deadCount": 0,
      "firstDeadAt": "2025-01-01T00:00:00Z"
    }
  ],
  "metadata": {
    "total": 0,
    "page": 0,
    "limit": 0,
    "sort": "string",
    "filter": {}
  },
  "operation": "string"
}
```

### 11. Replay several dead letters in the background

**POST** `/api/v1/tenants/{tenant_id}/dead-letters/replay`

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `ids` | array[string] | Yes | - |

**Request Example:**
```json
{
  "ids": [
    "string"
  ]
}
```

### 12. Get a dead letter

**GET** `/api/v1/tenants/{tenant_id}/dead-letters/{id}`

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `id` | string | Yes | - |

**Response:**

**data Field:** `DeadLetterDetailSchema`

| Field | Type | Required | Description |
|------------|------|------|------|
| `id` | string | Yes | - |
| `service` | string | No | - |
| `topic` | string | No | - |
| `eventId` | string | Yes | - |
| `state` | string | Yes | - |
| `summary` | DeadLetterSummarySchema | No | - |
| `lastError` | string | No | - |
| `failureCount` | integer | No | - |
| `deadCount` | integer | No | - |
| `firstDeadAt` | string | No | - |
| `lastDeadAt` | string | No | - |
| `notifiedAt` | string | No | - |
| `resolvedAt` | string | No | - |
| `resolvedBy` | string | No | - |
| `resolutionNote` | string | No | - |
| `message` | object | No | - |

**Response Example:**
```json
{
  "success": true,
  "code": 200,
  "message": "string",
  "userError": {
    "code": "string",
    "message": "string"
  },
  "data": {
    "id": "string",
    "service": "string",
    "topic": "string",
    "eventId": "string",
    "state": "string",
    "summary": {
      "storeCode": "string",
      "terminalNo": "string",
      "transactionNo": "string",
      "businessDate": "string",
      "businessCounter": "string"
    },
    "lastError": "string",
    "failureCount": 0,
    "deadCount": 0,
    "firstDeadAt": "2025-01-01T00:00:00Z"
  },
  "metadata": {
    "total": 0,
    "page": 0,
    "limit": 0,
    "sort": "string",
    "filter": {}
  },
  "operation": "string"
}
```

### 13. Discard a dead letter

**POST** `/api/v1/tenants/{tenant_id}/dead-letters/{id}/discard`

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `id` | string | Yes | - |

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `reason` | string | Yes | - |

**Request Example:**
```json
{
  "reason": "string"
}
```

**Response:**

**data Field:** `DeadLetterSchema`

| Field | Type | Required | Description |
|------------|------|------|------|
| `id` | string | Yes | - |
| `service` | string | No | - |
| `topic` | string | No | - |
| `eventId` | string | Yes | - |
| `state` | string | Yes | - |
| `summary` | DeadLetterSummarySchema | No | - |
| `lastError` | string | No | - |
| `failureCount` | integer | No | - |
| `deadCount` | integer | No | - |
| `firstDeadAt` | string | No | - |
| `lastDeadAt` | string | No | - |
| `notifiedAt` | string | No | - |
| `resolvedAt` | string | No | - |
| `resolvedBy` | string | No | - |
| `resolutionNote` | string | No | - |

**Response Example:**
```json
{
  "success": true,
  "code": 200,
  "message": "string",
  "userError": {
    "code": "string",
    "message": "string"
  },
  "data": {
    "id": "string",
    "service": "string",
    "topic": "string",
    "eventId": "string",
    "state": "string",
    "summary": {
      "storeCode": "string",
      "terminalNo": "string",
      "transactionNo": "string",
      "businessDate": "string",
      "businessCounter": "string"
    },
    "lastError": "string",
    "failureCount": 0,
    "deadCount": 0,
    "firstDeadAt": "2025-01-01T00:00:00Z"
  },
  "metadata": {
    "total": 0,
    "page": 0,
    "limit": 0,
    "sort": "string",
    "filter": {}
  },
  "operation": "string"
}
```

### 14. Replay a dead letter

**POST** `/api/v1/tenants/{tenant_id}/dead-letters/{id}/replay`

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `id` | string | Yes | - |

**Response:**

**data Field:** `ReplayResultSchema`

| Field | Type | Required | Description |
|------------|------|------|------|
| `id` | string | Yes | - |
| `outcome` | string | Yes | - |
| `error` | string | No | - |

**Response Example:**
```json
{
  "success": true,
  "code": 200,
  "message": "string",
  "userError": {
    "code": "string",
    "message": "string"
  },
  "data": {
    "id": "string",
    "outcome": "string",
    "error": "string"
  },
  "metadata": {
    "total": 0,
    "page": 0,
    "limit": 0,
    "sort": "string",
    "filter": {}
  },
  "operation": "string"
}
```

## Error Codes

Error responses are returned in the following format:

```json
{
  "success": false,
  "code": 400,
  "message": "Error message",
  "errorCode": "ERROR_CODE",
  "operation": "operation_name"
}
```
