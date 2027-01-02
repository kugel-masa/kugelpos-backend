# アカウントサービス API仕様書

## 概要

ユーザー認証とJWTトークン管理を提供するサービスです。

## サービス情報

- **ポート**: 8000
- **フレームワーク**: FastAPI
- **データベース**: MongoDB (PyMongo async API)

## ベースURL

- ローカル環境: `http://localhost:8000`
- 本番環境: `https://account.{domain}`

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

### アカウント

### 3. アカウント一覧取得

**GET** `/api/v1/accounts`

自分のテナントのアカウントを、ユーザー名の順に一覧で返します。スーパーユーザーだけが呼べます。停止中のアカウントも含み、パスワードやハッシュは返しません。

**クエリパラメータ:**

| パラメータ | 型 | 必須 | デフォルト | 説明 |
|------------|------|------|------------|------|
| `limit` | integer | No | 100 | Number of accounts per page |
| `page` | integer | No | 1 | Page number, from 1 |

**レスポンス:**

**dataフィールド:** `array[AccountSummary]`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `username` | string | Yes | - |
| `isSuperuser` | boolean | Yes | - |
| `isActive` | boolean | Yes | - |
| `createdAt` | string | Yes | - |
| `lastLogin` | string | No | - |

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
      "username": "string",
      "isSuperuser": true,
      "isActive": true,
      "createdAt": "2025-01-01T00:00:00Z",
      "lastLogin": "2025-01-01T00:00:00Z"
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

### 4. 自分のパスワード変更

**PUT** `/api/v1/accounts/password`

自分のパスワードを変更します。現在のパスワードが必要で、誤っていれば 400（エラーコード 408103）で断ります。変更前に発行したトークンは、有効期限まで使えます。

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `currentPassword` | string | Yes | - |
| `newPassword` | string | Yes | - |

**リクエスト例:**
```json
{
  "currentPassword": "string",
  "newPassword": "string"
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
  "data": null,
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

### 5. スーパーユーザー登録

**POST** `/api/v1/accounts/register`

スーパーユーザーを登録し、新しいテナントを作成します。テナントの導入用の鍵を X-Provisioning-Key ヘッダーで渡す必要があります（issue #138）。テナントがまだないためユーザーのトークンは使えず、以前は誰でも呼べました。テナントにすでにあるユーザー名は 409（エラーコード 408001）で断ります。

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `username` | string | Yes | - |
| `password` | string | Yes | - |
| `tenantId` | string | No | - |

**リクエスト例:**
```json
{
  "username": "string",
  "password": "string",
  "tenantId": "string"
}
```

**レスポンス:**

**dataフィールド:** `UserAccountResponse`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `username` | string | Yes | - |
| `password` | string | Yes | - |
| `tenantId` | string | Yes | - |
| `isSuperuser` | boolean | No | - |
| `isActive` | boolean | No | - |
| `createdAt` | string | Yes | - |
| `updatedAt` | string | No | - |
| `lastLogin` | string | No | - |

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
    "username": "string",
    "password": "string",
    "tenantId": "string",
    "isSuperuser": false,
    "isActive": true,
    "createdAt": "2025-01-01T00:00:00Z",
    "updatedAt": "2025-01-01T00:00:00Z",
    "lastLogin": "2025-01-01T00:00:00Z"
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

### 6. ユーザー登録

**POST** `/api/v1/accounts/register/user`

スーパーユーザーが、同じテナントに一般ユーザーを登録します。認証済みのスーパーユーザーだけが呼べます。テナントにすでにあるユーザー名は 409（エラーコード 408001）で断ります。

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `username` | string | Yes | - |
| `password` | string | Yes | - |
| `tenantId` | string | No | - |

**リクエスト例:**
```json
{
  "username": "string",
  "password": "string",
  "tenantId": "string"
}
```

**レスポンス:**

**dataフィールド:** `UserAccountResponse`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `username` | string | Yes | - |
| `password` | string | Yes | - |
| `tenantId` | string | Yes | - |
| `isSuperuser` | boolean | No | - |
| `isActive` | boolean | No | - |
| `createdAt` | string | Yes | - |
| `updatedAt` | string | No | - |
| `lastLogin` | string | No | - |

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
    "username": "string",
    "password": "string",
    "tenantId": "string",
    "isSuperuser": false,
    "isActive": true,
    "createdAt": "2025-01-01T00:00:00Z",
    "updatedAt": "2025-01-01T00:00:00Z",
    "lastLogin": "2025-01-01T00:00:00Z"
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

### 7. アクセストークン取得

**POST** `/api/v1/accounts/token`

ユーザーを認証し、JWTアクセストークンを発行します。

**レスポンス:**

**レスポンス例:**
```json
{
  "access_token": "string",
  "token_type": "string"
}
```

### 8. パスワードの再設定

**PUT** `/api/v1/accounts/{username}/password`

自分のテナントのほかのアカウントのパスワードを設定し直します。スーパーユーザーだけが呼べます。自分のアカウントは 400（エラーコード 408104）で断ります。自分のパスワードは、現在のパスワードを入力して変更します。存在しないユーザー名は 404（408101）で断ります。再設定の前に発行したトークンは、有効期限まで使えます。

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `username` | string | Yes | User name of the account |

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `newPassword` | string | Yes | - |

**リクエスト例:**
```json
{
  "newPassword": "string"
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
  "data": null,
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

### 9. アカウントの停止と再開

**PATCH** `/api/v1/accounts/{username}/status`

自分のテナントのアカウントを停止、または再開します。スーパーユーザーだけが呼べます。停止したアカウントはサインインできず、すでに発行したトークンもこのサービスでは断ります。ほかのサービスはトークンの署名と有効期限だけを確かめるため、期限が切れるまでは受け付けます。最後の有効なスーパーユーザーの停止は 409（エラーコード 408102）、存在しないユーザー名は 404（408101）で断ります。

**パスパラメータ:**

| パラメータ | 型 | 必須 | 説明 |
|------------|------|------|------|
| `username` | string | Yes | User name of the account |

**リクエストボディ:**

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `isActive` | boolean | Yes | - |

**リクエスト例:**
```json
{
  "isActive": true
}
```

**レスポンス:**

**dataフィールド:** `AccountSummary`

| フィールド | 型 | 必須 | 説明 |
|------------|------|------|------|
| `username` | string | Yes | - |
| `isSuperuser` | boolean | Yes | - |
| `isActive` | boolean | Yes | - |
| `createdAt` | string | Yes | - |
| `lastLogin` | string | No | - |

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
    "username": "string",
    "isSuperuser": true,
    "isActive": true,
    "createdAt": "2025-01-01T00:00:00Z",
    "lastLogin": "2025-01-01T00:00:00Z"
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
