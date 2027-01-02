# Stock Service WebSocket Specification

## Overview

The Stock service's WebSocket functionality is a system that provides real-time notifications of stock level changes. It instantly delivers alerts to connected clients when products fall below reorder points or minimum stock levels.

## WebSocket Endpoint

### Connection Information

**Endpoint:** `WebSocket /api/v1/ws/{tenant_id}/{store_code}`

**Implementation Location:** `websocket_endpoint` in `/services/stock/app/api/v1/stock.py`

**Authentication:** JWT authentication (in the first message)

**URL Example:**
```
ws://localhost:8006/api/v1/ws/tenant001/STORE001
```

## Authentication Mechanism

### JWT Authentication
**Implementation Location:** `/services/stock/app/websocket/authentication.py`

The token is not part of the URL, where access logs and proxies record it. The client sends it as its first message, right after the connection opens (issue #334):

```json
{
  "type": "auth",
  "token": "<JWT>"
}
```

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Stock service
    C->>S: WebSocket /api/v1/ws/{tenant_id}/{store_code}
    S-->>C: accept (no data yet)
    C->>S: {"type": "auth", "token": "JWT"}
    alt token accepted
        S-->>C: {"type": "connection", "status": "connected", ...}
        S-->>C: current alerts, then new alerts as they occur
        Note over C,S: until the token's exp: close 1008 "Token expired"
    else refused, or no auth message in time
        S-->>C: close 1008 and the reason
    end
```

```javascript
const ws = new WebSocket("wss://stock.example.com/api/v1/ws/tenant001/STORE001");
ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token }));
```

- Until the token is verified the server sends no data, and the connection receives no alerts.
- Only the first message is taken as the auth message. Anything else, a binary frame or a message over 8192 characters closes the connection with "No token provided".
- The auth message has to arrive within 10 seconds of the connection, or the server closes it with "Authentication timeout". Environment variable: `WEBSOCKET_AUTH_TIMEOUT_SECONDS`.
- A `token` query parameter is no longer read. A client that still uses one is closed, and its token still ends up in the logs: change the client.
- The server does not log the message.

**Authentication Errors:**
- Code: 1008 (Policy Violation)
- Reasons: "No token provided", "Authentication timeout", "Authentication failed", "Tenant ID mismatch", "Store mismatch"

**Accepted tokens:**
- A user JWT for the tenant follows any store of the tenant.
- A terminal JWT follows its own store only. The `store_code` in the path must be the terminal's own store; otherwise the connection is closed with "Store mismatch" (issue #331).
- The tenant is checked before the store.

**Token expiry:** the connection lives as long as its token. When the token's `exp` passes, the server closes it with code 1008 and the reason "Token expired"; connect again with a new token (issue #334).

## Message Formats

### 1. Connection Confirmation Message

Sent when the token is accepted:

```json
{
  "type": "connection",
  "status": "connected",
  "tenant_id": "tenant001",
  "store_code": "STORE001",
  "message": "Connected to stock alert service"
}
```

### 2. Stock Alerts

#### Reorder Point Alert
```json
{
  "type": "stock_alert",
  "alert_type": "reorder_point",
  "tenant_id": "tenant001",
  "store_code": "STORE001",
  "item_code": "ITEM001",
  "current_quantity": 15.0,
  "reorder_point": 20.0,
  "reorder_quantity": 50.0,
  "timestamp": "2025-01-05T12:00:00Z"
}
```

#### Minimum Stock Alert
```json
{
  "type": "stock_alert",
  "alert_type": "minimum_stock",
  "tenant_id": "tenant001",
  "store_code": "STORE001",
  "item_code": "ITEM002",
  "current_quantity": 8.0,
  "minimum_quantity": 10.0,
  "reorder_quantity": 30.0,
  "timestamp": "2025-01-05T12:00:00Z"
}
```

### 3. Ping/Pong Messages

Heartbeat for connection maintenance:
- Client sends: `"ping"`
- Server responds: `"pong"`

## Connection Management

### ConnectionManager

**Implementation Location:** `/services/stock/app/websocket/connection_manager.py`

```python
class ConnectionManager:
    """Manager for WebSocket connections"""

    def __init__(self):
        # Structure: {tenant_id: {store_code: set(websocket_connections)}}
        self._connections: Dict[str, Dict[str, Set[WebSocket]]] = {}
        self._lock = asyncio.Lock()
```

**Main Methods:**
- `connect()`: Register an authenticated connection
- `disconnect()`: Remove connection
- `send_to_store()`: Send to all connections in specific store
- `broadcast_to_tenant()`: Send to all stores in tenant
- `get_connection_count()`: Get connection count

**Hierarchical Structure:**
```
{tenant_id: {store_code: set(websockets)}}
```

## Alert Service

### AlertService

**Implementation Location:** `/services/stock/app/services/alert_service.py`

**Main Features:**

1. **Alert Evaluation Logic**
   ```python
   async def check_and_send_alerts(self, stock: StockDocument) -> None:
       """Check stock levels and send alerts if necessary"""
   ```

2. **Alert Types**
   - `reorder_point`: Stock quantity ≤ reorder point (only when reorder_point > 0)
   - `minimum_stock`: Stock quantity < minimum stock (only when minimum_quantity > 0)

3. **Cooldown Feature**
   - Default: 60 seconds
   - Environment variable: `ALERT_COOLDOWN_SECONDS`
   - Key format: `{alert_type}_{tenant_id}_{store_code}_{item_code}`

### Cooldown Implementation

Managed using an in-memory dictionary (`recent_alerts`) within AlertService.

```python
class AlertService:
    def __init__(self, connection_manager: ConnectionManager):
        self.connection_manager = connection_manager
        self.alert_cooldown = settings.ALERT_COOLDOWN_SECONDS
        self.recent_alerts: Dict[str, datetime] = {}  # Track recent alerts
        self._cleanup_task = None

    def _should_send_alert(self, alert_key: str) -> bool:
        """Check if we should send an alert based on cooldown"""
```

**Cleanup:**
- Background task (`_cleanup_old_alerts`) deletes old records every 10 minutes
- Implementation: `/services/stock/app/services/alert_service.py:38`

## Integration Points

### 1. Trigger on Stock Updates

**Implementation Location:** `/services/stock/app/services/stock_service.py:96`

```python
# Check for alerts if alert service is available
if self._alert_service:
    await self._alert_service.check_and_send_alerts(updated_stock)
```

### 2. On WebSocket Connection Establishment

**Implementation Location:** `websocket_endpoint` in `/services/stock/app/api/v1/stock.py`

When a WebSocket connection is established and its token accepted, current alert states are sent:
- Reorder point alerts for items below reorder point
- Minimum stock alerts for items below minimum quantity

## Performance Characteristics

1. **Connection Management**
   - Efficient connection management through hierarchical data structure
   - Concurrent execution control via asynchronous locks

2. **Message Delivery**
   - Bulk sending per store
   - Parallel delivery through asynchronous processing

3. **Cooldown**
   - Fast evaluation via in-memory cache
   - Prevents bloating through periodic cleanup

## Security

1. **Authentication**
   - JWT verification required, before any data is sent
   - The token is sent in the first message, not in the URL
   - Tenant ID matching confirmation

2. **Data Isolation**
   - Strict isolation at tenant and store levels
   - No access to other tenants' data

3. **Connection Limits**
   - Immediate disconnection on authentication failure, or when no auth message comes in time
   - After authentication, ignores invalid messages

## Error Handling

### WebSocket Connection Errors

| Code | Description | Action |
|------|-------------|--------|
| 1008 | Policy violation (authentication failure or timeout, or the token expired) | Connect again and send a valid token first |
| 1006 | Abnormal disconnection | Reconnection recommended |
| 1000 | Normal closure | Reconnect if needed |

### Message Send Errors

On send failure, individual connections are closed and removed from connection pool

## Limitations

1. **Scalability**
   - Connection management within single server instance
   - External message broker required for horizontal scaling

2. **Message Guarantees**
   - At-most-once delivery (no retries)
   - Possible message loss during disconnection

3. **Resource Limits**
   - Connection count depends on system resources
   - Memory usage consideration for high connection volumes