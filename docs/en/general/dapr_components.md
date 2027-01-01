# Kugelpos Dapr Components Specification

## Overview

The Kugelpos system uses Dapr (Distributed Application Runtime) for the following purposes:

- **State Store**: Redis-based caching and idempotency management
- **Pub/Sub Messaging**: Event-driven communication between services (via RabbitMQ)
- **Circuit Breaker**: Appropriate failover during failures

## Dapr Component Configuration

### State Store Components

#### 1. statestore (General State Store)

**Configuration File:** `/services/dapr/components/statestore.yaml`

```yaml
apiVersion: dapr.io/v1alpha1
kind: Component
metadata:
  name: statestore
spec:
  type: state.redis
  metadata:
  - name: redisHost
    value: redis:6379
  - name: ttlInSeconds
    value: "3600"
```

**Use Cases:**
- Idempotency management (duplicate event prevention)
- Tracking processed event IDs
- Circuit breaker backup functionality

**Used by Services:** Report, Journal, Stock

#### 2. cartstore (Cart-specific State Store)

**Configuration File:** `/services/dapr/components/cartstore.yaml`

```yaml
apiVersion: dapr.io/v1alpha1
kind: Component
metadata:
  name: cartstore
spec:
  type: state.redis
  metadata:
  - name: redisHost
    value: redis:6379
  - name: ttlInSeconds
    value: "36000"
```

**Use Cases:**
- Cart document caching
- State retention during transactions
- MongoDB complement for high-speed access

**Used by Services:** Cart

### Pub/Sub Components

#### 1. pubsub-tranlog-report (Transaction Log Distribution)

**Configuration File:** `/services/dapr/components/pubsub_tranlog_report.yaml`

```yaml
apiVersion: dapr.io/v1alpha1
kind: Component
metadata:
  name: pubsub-tranlog-report
spec:
  type: pubsub.rabbitmq
  metadata:
  - name: connectionString
    value: amqp://guest:guest@rabbitmq:5672
  - name: consumerID
    value: kugelpos-tranlog-consumer
```

**Event Flow:**
- **Publisher:** Cart Service
- **Subscribers:** Report Service, Journal Service, Stock Service
- **Topics:** Transaction completion, cancellation, refund

#### 2. pubsub-cashlog-report (Cash In/Out Log Distribution)

**Configuration File:** `/services/dapr/components/pubsub_cashlog_report.yaml`

**Event Flow:**
- **Publisher:** Terminal Service
- **Subscribers:** Report Service, Journal Service
- **Topics:** Cash in, cash out

#### 3. pubsub-opencloselog-report (Open/Close Log Distribution)

**Configuration File:** `/services/dapr/components/pubsub_opencloselog_report.yaml`

**Event Flow:**
- **Publisher:** Terminal Service
- **Subscribers:** Report Service, Journal Service
- **Topics:** Store open, store close

## Service-specific Dapr Usage Patterns

### Account Service
- **Dapr Usage:** None
- **Communication:** Direct HTTP (JWT issuance/verification)

### Terminal Service
- **Dapr Usage:** Pub/Sub (Publisher)
- **Published Events:**
  - `cashlog_report`: Cash in/out
  - `opencloselog_report`: Store open/close
- **Implementation:** PubsubManager → DaprClientHelper

### Master-data Service
- **Dapr Usage:** None
- **Communication:** Direct HTTP (master data provision)

### Cart Service
- **Dapr Usage:** State Store + Pub/Sub
- **State Store:** `cartstore` (cart caching)
- **Published Events:** `tranlog_report` (transaction logs)
- **Pattern:** State Machine + Plugin

### Report Service
- **Dapr Usage:** State Store + Pub/Sub (Subscriber)
- **State Store:** `statestore` (idempotency management)
- **Received Events:** All types of logs
- **Plugin:** Report generators

### Journal Service
- **Dapr Usage:** State Store + Pub/Sub (Subscriber)
- **State Store:** `statestore` (idempotency management)
- **Received Events:** All types of logs
- **Function:** Electronic journal storage

### Stock Service
- **Dapr Usage:** State Store + Pub/Sub (Subscriber)
- **State Store:** `statestore` (idempotency management)
- **Received Events:** `tranlog_report` (inventory updates)
- **Additional Function:** WebSocket alerts (non-Dapr dependent)

## Unified Dapr Client Implementation

### DaprClientHelper

**Implementation Location:** `/services/commons/src/kugel_common/utils/dapr_client_helper.py`

**Main Features:**
- Built-in circuit breaker (3 failures for 60-second block)
- Automatic retry mechanism
- Unified API for pub/sub and state store
- Non-blocking error handling

**Usage Example:**
```python
async with get_dapr_client() as client:
    # Publish event
    await client.publish_event("pubsub-tranlog-report", "tranlog_topic", data)
    
    # Save state
    await client.save_state("statestore", "event_123", {"processed": True})
    
    # Get state
    state = await client.get_state("statestore", "event_123")
```

### Migration from Legacy Implementation

**Migrated:**
- `PubsubManager` → `DaprClientHelper`
- `StateStoreManager` → `DaprClientHelper`

**Benefits of Unification:**
- Consistent error handling
- Integrated circuit breaker
- Centralized configuration

## Event-Driven Architecture Patterns

### Fan-out Pattern

```
Cart Service → tranlog_report → ┌─ Report Service
                               ├─ Journal Service
                               └─ Stock Service

Terminal Service → cashlog_report → ┌─ Report Service
                                   └─ Journal Service

Terminal Service → opencloselog_report → ┌─ Report Service
                                        └─ Journal Service
```

### Idempotency Guarantee Pattern

**Implementation:**
1. Check event_id when receiving event
2. Execute business logic only if unprocessed
3. Record event_id after processing completion

**Code Example:**
```python
async def handle_tranlog_event(event_data):
    event_id = event_data.get("event_id")
    
    # Idempotency check
    if await state_manager.is_processed(event_id):
        logger.info(f"Event {event_id} already processed")
        return
    
    # Execute business logic
    await process_transaction_log(event_data)
    
    # Mark as processed
    await state_manager.mark_processed(event_id)
```

The event_id is recorded before the publisher's delivery-status endpoint is notified, and that notification is best-effort: once the log is stored, a failed notification never fails the event. A redelivery found already processed sends the `received` notification again, in case the first one was lost.

### Redelivery and Dead Letters

A subscriber that cannot process an event answers `RETRY` with a 500, and the Dapr sidecar retries it (`dapr/components/pubsub-resiliency.yaml`: exponential back-off capped at 3 minutes, 18 retries, about 16-24 minutes in all). When the retries run out, the report-family components (`requeueInFailure: "false"`, `enableDeadLetter: "true"`) hand the message to RabbitMQ's dead-letter queue `dlq-<app-id>-<topic>`, where it is kept. The retries must finish within RabbitMQ's `consumer_timeout` (30 minutes): past it the broker requeues the unacknowledged message and the retries start over. `services/report/tests/unit/test_pubsub_redelivery_budget.py` checks both.

An event that cannot succeed on any delivery (no `event_id`, or a payload that does not match its schema) is answered `DROP` with a 200, and is not retried.

#### Giving up and recording the event (#230)

A subscriber does not wait for RabbitMQ's dead-letter queue. Each failure of an event is counted in a `dead_letter` record in the subscriber's tenant database (one per event id), with the last error described without the event's values. When the subscriber gives up, the record becomes **pending**, keeps the CloudEvent, and the subscriber answers `DROP`: the event leaves the queue, as it would with `SUCCESS`, and the record is its copy. `DROP` keeps "given up" apart from "processed" in the sidecar's log and metrics.

When it gives up depends on the failure (#350):

- **A failure known to clear by itself** is given up on the 17th of an episode (`DEAD_LETTER_GIVE_UP_AFTER_FAILURES`): another service or the database out of reach, a time-out, a failure MongoDB marks as retryable, or a `RetryableError` that the handler raises.
- **Any other failure** is given up on the first. It would come back the same on every delivery, and meanwhile hold one of the subscription's prefetch slots for about ten minutes; a few of them stop every event behind them. The list is in `kugel_common/dead_letter/transient.py`.

The 17 failures are about 10 minutes of redelivery (5 to 15 with the jitter), two deliveries short of the sidecar's 19, because a delivery that never reached the subscriber (a restart, a refused token) is not counted. Raising the count is refused by the budget test; lowering it is always safe. A failure of an event whose record is already pending is answered `DROP` at once.

One Slack notice is sent when a record becomes pending, after the subscriber has answered the sidecar, so a slow Slack does not hold the answer. A stopping service waits up to 5 seconds for the notices and bulk replays still running. Up to nine are sent one by one in five minutes per tenant and service, then one summary, then none until the next window, whose first notice mentions what was held back. The notice carries the summary (store, terminal, business date, counter), the error type and the API path, never the event content. report and journal no longer notify Slack on every failed attempt. The notices go to the incoming webhook in `SLACK_WEBHOOK_URL`. On the development stack, put it in `services/.env`, which compose reads and git ignores; not in a service's own `.env`, which pipenv also loads when the tests run, so the tests would post to Slack. Without it the services log a warning at startup and the records stay visible through `GET /api/v1/tenants/{tenant_id}/dead-letters?notified=false`.

The dead-letter queue `dlq-<app-id>-<topic>` stays as the last resort, for an event that cannot be recorded: the database was unreachable on the failures (the subscriber then announces "Events could not be recorded as dead letters" once per five minutes and keeps asking for redelivery), or the event has no tenant (report and journal answer `RETRY` and announce it). It has no expiry, since nothing else holds those events.

Every five minutes each subscriber sweeps its tenants:

- A failing record whose last failure is older than 30 minutes is past every redelivery. If its event id is in the state store, the event was processed after all and the record is deleted. Otherwise the sidecar gave up first, and the record becomes pending and is notified ("retries ran out before the subscriber gave up"). If some of its failures could not be recorded meanwhile (the database was down, for instance), the notice says "later failures could not be recorded" with the reason and leaves out the hint about the retries.
- A pending record whose notice was not sent (Slack failed, the process stopped) is notified again, up to five times. A notice can therefore arrive twice, rarely.

**Handling a dead letter.** List `GET /api/v1/tenants/{tenant_id}/dead-letters` (`state=pending` by default, `notified=false` for the records whose notice did not arrive), look at one (`GET .../{id}`, the content masked), fix the cause, and replay it (`POST .../{id}/replay`): the handler of this subscriber runs in this service, so the other subscribers see nothing, and the answer says `replayed`, `discarded` or `failed`. Several records go to `POST .../replay` (up to 100, accepted with 202 and replayed in the background). A record that needs no replay is discarded with a reason (`POST .../{id}/discard`). Replaying a transaction of a session whose settlement is final adds the log but does not change the frozen daily reports (#343). Signed-in users only; terminal and service-account tokens are refused.

**The dead-letter queues.** They are normally empty. After the "could not be recorded" notice, once the cause is fixed, look for messages:

```bash
rabbitmqctl list_queues name messages | grep '^dlq-' | awk '$2 > 0'
```

and move them back to the subscriber's own queue with a dynamic shovel, which only that subscriber reads. Enable the plugin for the occasion (`rabbitmq-plugins enable rabbitmq_shovel rabbitmq_shovel_management`), export the messages first if you want a copy, then:

```bash
rabbitmqctl set_parameter shovel requeue-<app>-<topic> \
  '{"src-protocol":"amqp091","src-uri":"amqp://","src-queue":"dlq-<app>-<topic>","src-delete-after":"queue-length",
    "dest-protocol":"amqp091","dest-uri":"amqp://","dest-queue":"<app>-<topic>"}'
```

The subscriber retries them and records the ones that still fail. A queue-length alert on `dlq-*` in the deployment's monitoring is recommended. On Azure Container Apps the resiliency is configured on the environment, not by `pubsub-resiliency.yaml`: keep it the same (exponential, `maxInterval: 3m`, `maxRetries: 18`), or every failing event reaches `dlq-*` before the subscriber gives up. `scripts/azure-pubsub-resiliency.sh` checks it, and sets it with `--apply`, from `pubsub-resiliency.yaml`. If the retries are too few anyway, the sweep's notices say so: a record stranded because the retries ran out names the `maxRetries` the subscriber needs.

On the publisher side, cart and terminal keep a delivery status per event. It is created as `pending` in the transaction that stores the log, and becomes `published` once the broker takes the event, or `publish_failed` if it refuses it. The republish job (every 5 minutes, for 24 hours) re-sends only `pending` and `publish_failed` events, and a `failed` one without `handed_off_at`: written before this status split, it is a publish the broker refused. Once the broker has taken an event, its durable queue holds it, and a copy would only be redelivered on its own. The exception is an event a consumer has read past: 15 minutes after the hand-off (`handed_off_at`), the consumer has acknowledged an event handed off later but still not this one. It is most likely not in the queue (published before the subscriber's queue existed, or processed with the acknowledgement lost), so it is sent once more (`republished_at`), by whichever worker takes the claim. The job runs in every uvicorn worker and replica; a conditional update of `publish_claim_expires_at`, valid for a little less than one interval, lets one of them send each event per run. An event still undelivered after 15 minutes raises one warning, whatever its status. The worker that sets `warning_sent_at` with a conditional update sends it, so the cron running in every uvicorn worker does not multiply it. RabbitMQ keeps its data in the `rabbitmq_data` volume with a fixed hostname, so queued events survive a container recreate (`stop.sh --clean` removes it).

### Authenticating Deliveries

The subscriber routes (`/api/v1/tranlog`, `/api/v1/cashlog` and `/api/v1/opencloselog` in report and journal, `/api/v1/tranlog` in stock) carry no JWT, and they pick the tenant database from the event body. They therefore accept only what the service's own sidecar delivers (#134). A daprd started with `APP_API_TOKEN` in its environment sends it as the `dapr-api-token` header on every request to its app. The route compares it with the app's `APP_API_TOKEN` and refuses a request without it, or with another value, with a 401, before the handler runs.

The app and its sidecar need the same value. A subscriber refuses to start without one, or on the development token published in `docker-compose.yaml`, unless `ALLOW_INSECURE_DEV_SECRETS=true` is set. `docker-compose.prod.yaml` requires it. The other services subscribe to nothing, so they do not need it.

## Redis Configuration and Key Separation

### Where the Keys Live

Every state store keeps its keys in Redis DB 0. Dapr prefixes each key with the app id of the service that wrote it: `<app-id>||<key>`. The prefix keeps services apart, not stores: the stores one service uses share its prefix, so their keys must not overlap. Cart's cartstore and masterstore both write under `cart||`, and stay apart only because every masterstore key starts with `mdcache:` and a cart key is `<tenant_id>:<cart UUID>`, a shape no masterstore key has (#332). Each value is a Redis hash with `data` and `version` fields, so read it with `HGET <key> data`, not `GET`.

| Store | Key | TTL | Used by Services |
|-------|-----|-----|------------------|
| statestore | `<app-id>\|\|<event id>` (idempotency) | 48 hours (per key) | Report, Journal, Stock |
| cartstore | `cart\|\|<tenant_id>:<cart_id>` (#332) | 10 hours | Cart |
| masterstore | `cart\|\|mdcache:…` | 300 seconds (default) | Cart |
| terminalstore | - | - | Unused |

```bash
docker compose exec redis redis-cli -n 0 --scan --pattern 'cart||*'
docker compose exec redis redis-cli -n 0 HGET 'cart||<tenant_id>:<cart_id>' data
```

Dapr's `state.redis` reads the DB number only from `redisDB`. The components used to set `databaseIndex` (1, 2 and 3), which Dapr never read, so the stores have always been in DB 0. Moving a store to its own DB is a migration, not a configuration change: the moment a sidecar switches, it stops finding the keys already in DB 0, carts in flight among them, and during a rolling update the replicas on the old and the new DB see different carts. It would not protect carts from eviction either, since `maxmemory` and eviction apply to the whole Redis instance.

### TTL Configuration Rationale

- **statestore (48 hours)**: Each idempotency key carries its own `ttlInSeconds` (`EVENT_IDEMPOTENCY_TTL_SECONDS` in report / journal / stock), overriding the component's 1-hour default. It has to outlive the publishers' republish window: cart and terminal re-send an event the broker has not taken under its original event_id for 24 hours
- **cartstore (10 hours)**: Medium-term storage to support long-duration transactions

## Performance Considerations

### Connection Pool Configuration

```python
# httpx.AsyncClient configuration
timeout=httpx.Timeout(30.0)
limits=httpx.Limits(max_keepalive_connections=20, max_connections=100)
```

### Batch Processing

- No batch size limit for message reception
- Sequential processing prioritizes reliability
- Circuit breaker protection during failures

### Monitoring Metrics

- **Connection Count**: Active Dapr connections
- **Circuit Breaker Status**: CLOSED/OPEN/HALF_OPEN
- **Event Processing Rate**: Success/failure/skip
- **Latency**: pub/sub delivery time

## Operational Considerations

### Circuit Breaker Behavior

1. **CLOSED (Normal)**: All requests pass through
2. **OPEN (Blocked)**: All requests immediately fail
3. **HALF_OPEN (Recovery Attempt)**: Test request determines state

### Failure Behavior

- **Redis Failure**: State store fallback, tolerate duplicate processing
- **Pub/Sub (RabbitMQ) Failure**: Skip event delivery, log records
- **Network Failure**: Automatic retry, exponential backoff

### Impact of Configuration Changes

- **TTL Changes**: No impact on existing data, applies to new data
- **DB Index Changes**: Existing data inaccessible, requires careful migration
- **Timeout Changes**: Immediate effect, ongoing requests continue
