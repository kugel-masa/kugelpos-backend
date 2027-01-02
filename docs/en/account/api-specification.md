# Account Service API Specification

## Overview

Provides user authentication and JWT token management.

## Service Information

- **Port**: 8000
- **Framework**: FastAPI
- **Database**: MongoDB (PyMongo async API)

## Base URL

- Local Environment: `http://localhost:8000`
- Production Environment: `https://account.{domain}`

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

### Account

### 3. List Accounts

**GET** `/api/v1/accounts`

List the accounts of the caller's tenant, in order of user name

Only a superuser may call it. Deactivated accounts are included, and no
password or hash is returned.

**Query Parameters:**

| Parameter | Type | Required | Default | Description |
|------------|------|------|------------|------|
| `limit` | integer | No | 100 | Number of accounts per page |
| `page` | integer | No | 1 | Page number, from 1 |

**Response:**

**data Field:** `array[AccountSummary]`

| Field | Type | Required | Description |
|------------|------|------|------|
| `username` | string | Yes | - |
| `isSuperuser` | boolean | Yes | - |
| `isActive` | boolean | Yes | - |
| `createdAt` | string | Yes | - |
| `lastLogin` | string | No | - |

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

### 4. Change Own Password

**PUT** `/api/v1/accounts/password`

Change the caller's own password

The current password is required; a wrong one is refused with 400 and error
code 408103. Tokens issued before the change stay valid until they expire.

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `currentPassword` | string | Yes | - |
| `newPassword` | string | Yes | - |

**Request Example:**
```json
{
  "currentPassword": "string",
  "newPassword": "string"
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

### 5. Register Super User

**POST** `/api/v1/accounts/register`

Register a new superuser and create a new tenant

This endpoint is used for initial setup of a tenant and its admin user.
It requires the deployment's tenant provisioning key in the
X-Provisioning-Key header (issue #138): it takes no user token, since the
tenant does not exist yet, and was open to anyone.

A user name the tenant already has is refused with 409 and error code 408001.

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `username` | string | Yes | - |
| `password` | string | Yes | - |
| `tenantId` | string | No | - |

**Request Example:**
```json
{
  "username": "string",
  "password": "string",
  "tenantId": "string"
}
```

**Response:**

**data Field:** `UserAccountResponse`

| Field | Type | Required | Description |
|------------|------|------|------|
| `username` | string | Yes | - |
| `password` | string | Yes | - |
| `tenantId` | string | Yes | - |
| `isSuperuser` | boolean | No | - |
| `isActive` | boolean | No | - |
| `createdAt` | string | Yes | - |
| `updatedAt` | string | No | - |
| `lastLogin` | string | No | - |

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

### 6. Register User By Superuser

**POST** `/api/v1/accounts/register/user`

Register a new regular user in the tenant by a superuser

This endpoint is protected and can only be called by authenticated superusers

A user name the tenant already has is refused with 409 and error code 408001.

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `username` | string | Yes | - |
| `password` | string | Yes | - |
| `tenantId` | string | No | - |

**Request Example:**
```json
{
  "username": "string",
  "password": "string",
  "tenantId": "string"
}
```

**Response:**

**data Field:** `UserAccountResponse`

| Field | Type | Required | Description |
|------------|------|------|------|
| `username` | string | Yes | - |
| `password` | string | Yes | - |
| `tenantId` | string | Yes | - |
| `isSuperuser` | boolean | No | - |
| `isActive` | boolean | No | - |
| `createdAt` | string | Yes | - |
| `updatedAt` | string | No | - |
| `lastLogin` | string | No | - |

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

### 7. Login For Access Token

**POST** `/api/v1/accounts/token`

Authenticate user and provide a JWT access token

The client_id field in the form is used as the tenant_id for multi-tenant support

**Response:**

**Response Example:**
```json
{
  "access_token": "string",
  "token_type": "string"
}
```

### 8. Reset Password

**PUT** `/api/v1/accounts/{username}/password`

Set the password of another account of the caller's tenant

Only a superuser may call it. The caller's own account is refused with 400
and error code 408104: their own password is changed with the current one. An
unknown user name is refused with 404 and 408101. Tokens issued before the
reset stay valid until they expire.

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `username` | string | Yes | User name of the account |

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `newPassword` | string | Yes | - |

**Request Example:**
```json
{
  "newPassword": "string"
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

### 9. Update Account Status

**PATCH** `/api/v1/accounts/{username}/status`

Deactivate or reactivate an account of the caller's tenant

Only a superuser may call it. A deactivated account cannot sign in, and this
service refuses the tokens it already holds. The other services check only a
token's signature and expiry, so they accept one until it expires.

The tenant's last active superuser is refused with 409 and error code 408102,
an unknown user name with 404 and 408101.

**Path Parameters:**

| Parameter | Type | Required | Description |
|------------|------|------|------|
| `username` | string | Yes | User name of the account |

**Request Body:**

| Field | Type | Required | Description |
|------------|------|------|------|
| `isActive` | boolean | Yes | - |

**Request Example:**
```json
{
  "isActive": true
}
```

**Response:**

**data Field:** `AccountSummary`

| Field | Type | Required | Description |
|------------|------|------|------|
| `username` | string | Yes | - |
| `isSuperuser` | boolean | Yes | - |
| `isActive` | boolean | Yes | - |
| `createdAt` | string | Yes | - |
| `lastLogin` | string | No | - |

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
