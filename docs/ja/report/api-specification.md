# レポートサービス API仕様書

## 概要

売上レポートと日次サマリーを生成するサービスです。プラグインアーキテクチャを採用しています。

## サービス情報

- **ポート**: 8004
- **フレームワーク**: FastAPI
- **データベース**: MongoDB (PyMongo async API)

## ベースURL

- ローカル環境: `http://localhost:8004`
- 本番環境: `https://report.{domain}`

## 認証

以下の認証方法をサポートしています：

### APIキー認証
- ヘッダー: `X-API-Key: {api_key}`
- 用途: 端末からのAPI呼び出し

### JWTトークン認証
- ヘッダー: `Authorization: Bearer {token}`
- 用途: 管理者によるシステム操作

## 共通レスポンス形式

```json
{
  "success": true,
  "code": 200,
  "message": "操作が正常に完了しました",
  "data": {
    "...": "..."
  },
  "operation": "operation_name"
}
```

## APIエンドポイント

### システム

### 1. ルートエンドポイント

**GET** `/`

ルートエンドポイントです。ウェルカムメッセージとAPI情報を返します。

**レスポンス:**

### 2. ヘルスチェック

**GET** `/health`

ヘルスチェックエンドポイントです。サービスの稼働状態を監視します。

**レスポンス:**

**レスポンス例:**
```json
{
  "status": "healthy",
  "timestamp": "string",
  "service": "string",
  "version": "string",
  "checks": {}
}
```

### テナント

### 3. テナント作成

**POST** `/api/v1/tenants`

新しいテナントを作成します。必要なデータベースコレクションとインデックスをセットアップします。

**クエリパラメータ:**

| パラメータ | 型 | 必須 | デフォルト | 説明 |
|------------|------|------|------------|------|
| `is_terminal_service` | string | No | False | - |

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenantId` | string | Yes | - |

**リクエスト例:**
```json
{
  "tenantId": "string"
}
```

**レスポンス:**

**レスポンス例:**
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

### 店舗

### 4. Preview Settlement

**GET** `/api/v1/internal/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/settlement-preview`

What confirming would record now, without storing anything.

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |
| `terminal_no` | integer | Yes | - |

**クエリパラメータ:**

| パラメータ | 型 | 必須 | デフォルト | 説明 |
|------------|------|------|------------|------|
| `business_counter` | integer | Yes | - | - |
| `business_date` | string | Yes | - | - |
| `open_counter` | integer | Yes | - | - |
| `seq` | string | No | - | - |
| `cash_log_count` | string | No | - | - |
| `physical_amount` | string | No | - | - |

**レスポンス:**

**dataフィールド:** `SettlementPreviewResponse`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenantId` | string | Yes | - |
| `storeCode` | string | Yes | - |
| `terminalNo` | integer | Yes | - |
| `businessCounter` | integer | Yes | - |
| `businessDate` | string | Yes | - |
| `openCounter` | integer | Yes | - |
| `settledBy` | string | No | - |
| `settledAt` | string | Yes | - |
| `declaredCount` | integer | No | - |
| `declaredSource` | string | Yes | - |
| `includedCount` | integer | Yes | - |
| `includedRanges` | array[NumberRangeSchema] | No | - |
| `missingCount` | integer | Yes | - |
| `missingRanges` | array[NumberRangeSchema] | No | - |
| `duplicateNumbers` | array[integer] | No | - |
| `serverNumberedCount` | integer | No | - |
| `declaredCashLogCount` | integer | No | - |
| `cashLogCount` | integer | Yes | - |
| `missingCashLogCount` | integer | Yes | - |
| `expectedCash` | ExpectedCashSchema | Yes | - |
| `physicalAmount` | number | No | - |
| `difference` | number | No | - |
| `settled` | boolean | Yes | - |

**レスポンス例:**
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
    "businessCounter": 0,
    "businessDate": "string",
    "openCounter": 0,
    "settledBy": "string",
    "settledAt": "string",
    "declaredCount": 0,
    "declaredSource": "string"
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

### 5. Confirm Settlement

**POST** `/api/v1/internal/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/settlements`

Confirm a terminal session's settlement from the logs that have arrived.

A provisional settlement is recomputed and replaced; a final one is returned
as stored. Missing or duplicate transactions never refuse the settlement;
they are recorded.

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |
| `terminal_no` | integer | Yes | - |

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `businessCounter` | integer | Yes | - |
| `businessDate` | string | Yes | - |
| `openCounter` | integer | Yes | - |
| `settledAt` | string | Yes | - |
| `seq` | integer | No | - |
| `cashLogCount` | integer | No | - |
| `physicalAmount` | number | No | - |
| `settledBy` | string | No | - |

**リクエスト例:**
```json
{
  "businessCounter": 0,
  "businessDate": "string",
  "openCounter": 0,
  "settledAt": "string",
  "seq": 0,
  "cashLogCount": 0,
  "physicalAmount": 0.0,
  "settledBy": "string"
}
```

**レスポンス:**

**dataフィールド:** `SettlementConfirmResponse`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenantId` | string | Yes | - |
| `storeCode` | string | Yes | - |
| `terminalNo` | integer | Yes | - |
| `businessCounter` | integer | Yes | - |
| `businessDate` | string | Yes | - |
| `openCounter` | integer | Yes | - |
| `settledBy` | string | No | - |
| `settledAt` | string | Yes | - |
| `declaredCount` | integer | No | - |
| `declaredSource` | string | Yes | - |
| `includedCount` | integer | Yes | - |
| `includedRanges` | array[NumberRangeSchema] | No | - |
| `missingCount` | integer | Yes | - |
| `missingRanges` | array[NumberRangeSchema] | No | - |
| `duplicateNumbers` | array[integer] | No | - |
| `serverNumberedCount` | integer | No | - |
| `declaredCashLogCount` | integer | No | - |
| `cashLogCount` | integer | Yes | - |
| `missingCashLogCount` | integer | Yes | - |
| `expectedCash` | ExpectedCashSchema | Yes | - |
| `physicalAmount` | number | No | - |
| `difference` | number | No | - |
| `settlementId` | string | Yes | - |
| `state` | string | Yes | - |
| `recordedAt` | string | Yes | - |
| `finalizedAt` | string | No | - |
| `created` | boolean | Yes | - |

**レスポンス例:**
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
    "businessCounter": 0,
    "businessDate": "string",
    "openCounter": 0,
    "settledBy": "string",
    "settledAt": "string",
    "declaredCount": 0,
    "declaredSource": "string"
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

### 6. 店舗レポート取得

**GET** `/api/v1/tenants/{tenant_id}/stores/{store_code}/reports`

Get a report for the entire store.

This endpoint requires either a JWT token or an API key with terminal_id.
It provides different types of reports (sales, category, item) at different
scopes (flash, daily) for the specified store.

Daily scope (#343): the report is the settled sessions' frozen reports,
merged when the scope has more than one session. A session in scope that
has a log but no final settlement refuses the report with 403 / 412101,
and data.unsettledSessions names it. A daily report returns the whole
frozen report (limit and page are not applied), carries missingCount and
missingRanges, and a date-range daily report carries the cash section.
Flash is computed live, as before.

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |

**クエリパラメータ:**

| パラメータ | 型 | 必須 | デフォルト | 説明 |
|------------|------|------|------------|------|
| `terminal_id` | string | No | - | Terminal ID for api_key authentication |
| `report_scope` | string | Yes | - | Scope of the report: flash, daily |
| `report_type` | string | Yes | - | Type of the report: sales, category, ite |
| `business_date` | string | No | - | Business date for flash and daily (singl |
| `business_date_from` | string | No | - | Start date for date range (YYYYMMDD form |
| `business_date_to` | string | No | - | End date for date range (YYYYMMDD format |
| `open_counter` | integer | No | - | Open counter for flash and daily, None f |
| `business_counter` | integer | No | - | この営業回数のセッションだけに絞る。該当するセッションが無い daily は空のレポートになる |
| `limit` | integer | No | 100 | Records per page, 1 to 1000 |
| `page` | integer | No | 1 | Page number, from 1 |
| `is_terminal_service` | string | No | False | - |
| `sort` | string | No | - | ?sort=field1:1,field2:-1 (1 asc/-1 desc) |

**レスポンス:**

**レスポンス例:**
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

### 7. List Settlements

**GET** `/api/v1/tenants/{tenant_id}/stores/{store_code}/settlements`

The store's settlement records, by business date, terminal and session.

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |

**クエリパラメータ:**

| パラメータ | 型 | 必須 | デフォルト | 説明 |
|------------|------|------|------------|------|
| `terminal_no` | string | No | - | - |
| `business_counter` | string | No | - | - |
| `business_date_from` | string | No | - | - |
| `business_date_to` | string | No | - | - |
| `state` | string | No | - | - |
| `limit` | integer | No | 100 | - |
| `page` | integer | No | 1 | - |
| `is_terminal_service` | string | No | False | - |

**レスポンス:**

**dataフィールド:** `array[SettlementRecordResponse]`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenantId` | string | Yes | - |
| `storeCode` | string | Yes | - |
| `terminalNo` | integer | Yes | - |
| `businessCounter` | integer | Yes | - |
| `businessDate` | string | Yes | - |
| `openCounter` | integer | Yes | - |
| `settledBy` | string | No | - |
| `settledAt` | string | Yes | - |
| `declaredCount` | integer | No | - |
| `declaredSource` | string | Yes | - |
| `includedCount` | integer | Yes | - |
| `includedRanges` | array[NumberRangeSchema] | No | - |
| `missingCount` | integer | Yes | - |
| `missingRanges` | array[NumberRangeSchema] | No | - |
| `duplicateNumbers` | array[integer] | No | - |
| `serverNumberedCount` | integer | No | - |
| `declaredCashLogCount` | integer | No | - |
| `cashLogCount` | integer | Yes | - |
| `missingCashLogCount` | integer | Yes | - |
| `expectedCash` | ExpectedCashSchema | Yes | - |
| `physicalAmount` | number | No | - |
| `difference` | number | No | - |
| `settlementId` | string | Yes | - |
| `state` | string | Yes | - |
| `recordedAt` | string | Yes | - |
| `finalizedAt` | string | No | - |

**レスポンス例:**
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
      "businessCounter": 0,
      "businessDate": "string",
      "openCounter": 0,
      "settledBy": "string",
      "settledAt": "string",
      "declaredCount": 0,
      "declaredSource": "string"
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

### 8. 端末レポート取得

**GET** `/api/v1/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/reports`

Get a report for a specific terminal.

This endpoint requires either a JWT token or an API key with terminal_id.
It provides different types of reports (sales, category, item) at different
scopes (flush, daily) for the specified terminal.

Daily scope (#343): the terminal's settled sessions' frozen reports; one
session's is returned as frozen, several are merged. A session with a log
but no final settlement refuses the report with 403 / 412101, and
data.unsettledSessions names it. limit and page are not applied to a daily
report, which carries missingCount and missingRanges. Flash is live.

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |
| `terminal_no` | integer | Yes | - |

**クエリパラメータ:**

| パラメータ | 型 | 必須 | デフォルト | 説明 |
|------------|------|------|------------|------|
| `terminal_id` | string | No | - | Terminal ID for api_key authentication |
| `report_scope` | string | Yes | - | Scope of the report: flash, daily |
| `report_type` | string | Yes | - | Type of the report: sales, category, ite |
| `business_date` | string | No | - | Business date for flash and daily (singl |
| `business_date_from` | string | No | - | Start date for date range (YYYYMMDD form |
| `business_date_to` | string | No | - | End date for date range (YYYYMMDD format |
| `open_counter` | integer | No | - | Open counter for flash and daily, None f |
| `business_counter` | integer | No | - | この営業回数のセッションだけに絞る。該当するセッションが無い daily は空のレポートになる |
| `limit` | integer | No | 100 | Records per page, 1 to 1000 |
| `page` | integer | No | 1 | Page number, from 1 |
| `is_terminal_service` | string | No | False | - |
| `sort` | string | No | - | ?sort=field1:1,field2:-1 (1 asc/-1 desc) |

**レスポンス:**

**レスポンス例:**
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

### トランザクション

### 9. 取引データ受信

**POST** `/api/v1/tenants/{tenant_id}/stores/{store_code}/terminals/{terminal_no}/transactions`

取引データを受信します。カートサービスからの取引データを処理します。

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `store_code` | string | Yes | - |
| `terminal_no` | string | Yes | - |

**クエリパラメータ:**

| パラメータ | 型 | 必須 | デフォルト | 説明 |
|------------|------|------|------------|------|
| `terminal_id` | string | No | - | terminal_id should be provided by query  |
| `is_terminal_service` | string | No | False | - |

**リクエストボディ:**

**レスポンス:**

**dataフィールド:** `TranResponse`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenantId` | string | Yes | - |
| `storeCode` | string | Yes | - |
| `terminalNo` | integer | Yes | - |
| `transactionNo` | integer | Yes | - |

**レスポンス例:**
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

### イベント処理

### 10. 現金ログ処理

**POST** `/api/v1/cashlog`

入出金ログを処理します。Dapr pub/sub経由で受信した入出金イベントを処理します。

**レスポンス:**

### 11. 開閉店ログ処理

**POST** `/api/v1/opencloselog`

開閉店ログを処理します。Dapr pub/sub経由で受信した端末状態変更イベントを処理します。

**レスポンス:**

### 12. 取引ログ処理

**POST** `/api/v1/tranlog`

取引ログを処理します。Dapr pub/sub経由で受信した取引ログイベントを処理します。

**レスポンス:**

### デッドレター

### 13. デッドレター一覧取得

**GET** `/api/v1/tenants/{tenant_id}/dead-letters`

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |

**クエリパラメータ:**

| パラメータ | 型 | 必須 | デフォルト | 説明 |
|------------|------|------|------------|------|
| `state` | string | No | pending | pending / replaying / replayed / discard |
| `topic` | string | No | - | - |
| `notified` | string | No | - | - |
| `dead_from` | string | No | - | - |
| `dead_to` | string | No | - | - |
| `limit` | integer | No | 50 | - |
| `page` | integer | No | 1 | - |

**レスポンス:**

**dataフィールド:** `array[DeadLetterSchema]`

| フィールド | 型 | 必須 | 説明 |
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

**レスポンス例:**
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

### 14. デッドレターのまとめての流し直し（裏で処理）

**POST** `/api/v1/tenants/{tenant_id}/dead-letters/replay`

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `ids` | array[string] | Yes | - |

**リクエスト例:**
```json
{
  "ids": [
    "string"
  ]
}
```

### 15. デッドレター照会

**GET** `/api/v1/tenants/{tenant_id}/dead-letters/{id}`

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `id` | string | Yes | - |

**レスポンス:**

**dataフィールド:** `DeadLetterDetailSchema`

| フィールド | 型 | 必須 | 説明 |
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

**レスポンス例:**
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

### 16. デッドレターの破棄

**POST** `/api/v1/tenants/{tenant_id}/dead-letters/{id}/discard`

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `id` | string | Yes | - |

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `reason` | string | Yes | - |

**リクエスト例:**
```json
{
  "reason": "string"
}
```

**レスポンス:**

**dataフィールド:** `DeadLetterSchema`

| フィールド | 型 | 必須 | 説明 |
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

**レスポンス例:**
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

### 17. デッドレターの流し直し

**POST** `/api/v1/tenants/{tenant_id}/dead-letters/{id}/replay`

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `tenant_id` | string | Yes | - |
| `id` | string | Yes | - |

**レスポンス:**

**dataフィールド:** `ReplayResultSchema`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `id` | string | Yes | - |
| `outcome` | string | Yes | - |
| `error` | string | No | - |

**レスポンス例:**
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

## エラーコード

エラーレスポンスは以下の形式で返されます：

```json
{
  "success": false,
  "code": 400,
  "message": "エラーメッセージ",
  "errorCode": "ERROR_CODE",
  "operation": "operation_name"
}
```
