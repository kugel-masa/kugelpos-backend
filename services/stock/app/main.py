# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, status, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from logging import getLogger
from datetime import datetime
import platform
import os
import json

from kugel_common.utils.logging_setup import configure_logging

# Load logging configuration from the specified file
logging_conf_path = os.path.join(os.path.dirname(__file__), "logging.conf")
configure_logging(logging_conf_path)
logger = getLogger(__name__)
logger.info("Application started - stock service")

# Import the required application modules after the logger is configured  # This ensures all imported modules use the configured logger
from kugel_common.database import database as db_helper
from kugel_common.schemas.api_response import ApiResponse
from kugel_common.schemas.health import HealthCheckResponse, HealthStatus, ComponentHealth
from kugel_common.utils.health_check import HealthChecker
from kugel_common.exceptions import register_exception_handlers
from kugel_common.middleware.log_requests import log_requests
from kugel_common.middleware.http_compression import add_gzip_response_middleware
from kugel_common.middleware.request_body_limit import add_request_body_limit_middleware
from kugel_common.middleware.unhandled_error import add_unhandled_error_middleware
from kugel_common.exceptions.error_codes import ErrorCode
from kugel_common.config.service_urls import verify_service_urls
from app.api.v1.stock import router as v1_stock_router
from app.api.v1.tenant import router as v1_tenant_router
from app.config.settings import settings
from app.utils.state_store_manager import state_store_manager
from app.services.multi_tenant_snapshot_scheduler import MultiTenantSnapshotScheduler
from app.dependencies.get_scheduler import set_scheduler
from app.dependencies.get_alert_service import set_alert_service
from app.dependencies.get_stock_service import get_db_from_tenant
from app.websocket.connection_manager import ConnectionManager
from app.services.alert_service import AlertService
from app.api.v1.stock import notify_processed, process_transaction_event
from app.exceptions.stock_error_codes import StockErrorCode
from kugel_common.dead_letter.after_answer import wait_for_notices
from kugel_common.dead_letter.replay import wait_for_background_replays
from kugel_common.dead_letter.router import build_dead_letter_router
from kugel_common.dead_letter.sweep import DeadLetterSweeper


async def _event_is_processed(event_id: str):
    """Whether the state store holds this event id; None when it cannot be asked (#230)."""
    state, error = await state_store_manager.get_state(event_id)
    if error:
        return None
    return bool(state)


dead_letter_sweeper = DeadLetterSweeper(
    service="stock", db_name_prefix=settings.DB_NAME_PREFIX, is_processed=_event_is_processed
)

# Create a FastAPI instance with API documentation URLs enabled
# Inter-service URL settings this service actually reads. Verified during
# startup so a deployment that omits one fails here instead of serving
# traffic that dies on a localhost default three retries later (#159).
REQUIRED_SERVICE_URLS = [
    "BASE_URL_TERMINAL",
    "BASE_URL_CART",
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    verify_service_urls("stock", REQUIRED_SERVICE_URLS, advisory=["TOKEN_URL"])
    await startup_event()
    yield
    await close_event()


app = FastAPI(lifespan=lifespan, docs_url="/docs", redoc_url="/redoc")

# Create global instances for WebSocket support
connection_manager = ConnectionManager()
alert_service = AlertService(connection_manager)

# Enable remote debugging if DEBUG flag is set to "true"  # This allows attaching a debugger to the running service
IS_DEBUG = settings.DEBUG.lower() == "true"
if IS_DEBUG:
    import debugpy

    debug_port = settings.DEBUG_PORT
    debugpy.listen(("0.0.0.0", debug_port))
    logger.debug(f"Debugging enabled on port {debug_port}")
    debugpy.wait_for_client()


# Include API routers with appropriate prefixes for versioning  # Each router handles a specific domain of functionality
app.include_router(v1_stock_router, prefix="/api/v1")
app.include_router(v1_tenant_router, prefix="/api/v1")
# Records of the events this service could not process: list, replay, discard (#230)
app.include_router(
    build_dead_letter_router(
        service="stock",
        db_name_prefix=settings.DB_NAME_PREFIX,
        conflict_error_code=StockErrorCode.DEAD_LETTER_NOT_PENDING,
        core=process_transaction_event,
        on_processed=notify_processed,
    ),
    prefix="/api/v1",
)

# Add middleware to log all HTTP requests with service name "stock"
app.middleware("http")(log_requests("stock"))

# Compress responses for clients that send Accept-Encoding: gzip.
# Registered after log_requests so compression runs outermost and the
# request log still observes the uncompressed body.
add_gzip_response_middleware(app)

# Bound the request body this service will hold (issue #195). Registered LAST so
# it runs OUTERMOST: FastAPI reads the body before it resolves a route's
# dependencies, so without this an unauthenticated caller decides how much
# memory the worker spends and the 401 arrives only after the body is held.
add_request_body_limit_middleware(
    app,
    max_bytes=settings.MAX_REQUEST_BODY_BYTES,
    error_code=ErrorCode.REQUEST_BODY_TOO_LARGE,
)

# Answer an unhandled exception from inside CORS (issue #202). Registered
# immediately before CORS so it runs just inside it: Starlette builds
# ServerErrorMiddleware around the whole user stack, so without this the 500
# is emitted outside CORS and a browser is given nothing to read.
add_unhandled_error_middleware(app)

# CORS must be registered LAST so it runs OUTERMOST (Starlette's add_middleware
# inserts at index 0, so the last registration is the outermost layer).
#
# Registered first, it ran innermost, and every response generated outside it
# bypassed it - the request-body 413 (issue #195) above all. A browser is
# handed an opaque network failure rather than the status it actually got, so
# a client cannot tell a permanent 413 (split the payload) from a transient
# error (retry).
#
# Outermost here means outermost among the USER middleware. Starlette builds
# ServerErrorMiddleware outside all of it, so an unhandled 500 still bypasses
# CORS - including this service's own generic handler, which Starlette lifts
# out of ExceptionMiddleware because it is keyed on Exception. Tracked in
# issue #202; not fixed by this ordering.
#
# Safe to sit outside the body ceiling: CORSMiddleware never touches `receive`,
# so nothing buffers ahead of the limit. Preflight OPTIONS now short-circuits
# before the body is read at all.
# allow_credentials stays off (issue #199). It governs cookies and TLS client
# certificates — what a browser attaches by itself — and this system has
# neither: authentication is an Authorization bearer token or an X-API-KEY
# header, which a page has to set explicitly and a hostile one cannot obtain.
# Turning it on bought nothing and cost the wildcard its meaning: the CORS spec
# forbids "*" together with credentials, and Starlette resolves that by echoing
# the caller's own Origin instead — so every origin was allowed to send
# credentials, which is exactly what the rule exists to prevent.
#
# Narrowing allow_origins is a separate question, open until a browser client
# exists and its origin is known (issue #199).
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Allow requests from any origin
    allow_credentials=False,  # No cookie auth here - see the note above (issue #199)
    allow_methods=["*"],  # Allow all HTTP methods (GET, POST, etc.)
    allow_headers=["*"],  # Allow all HTTP headers
)

# Register global exception handlers for consistent error responses
register_exception_handlers(app)


# Define Dapr pub/sub subscription endpoints  # This tells Dapr which topics to subscribe to and which routes to invoke when messages arrive
@app.get("/dapr/subscribe")
def subscribe_topics():
    """
    Define Dapr pub/sub subscriptions for this service.

    This endpoint is called by Dapr during startup to determine which pub/sub topics
    this service should subscribe to. When a message is published to one of these topics,
    Dapr will deliver it to the specified route.

    Returns:
        list: List of subscription configurations with pubsubname, topic, and route
    """
    return [{"pubsubname": "pubsub-tranlog-report", "topic": "topic-tranlog", "route": "/api/v1/tranlog"}]


@app.get("/")
async def root():
    """
    Root endpoint that returns a welcome message.
    Useful for health checks and API verification.

    Returns:
        dict: A welcome message with API version information
    """
    return {"message": "Welcome to Kugel-POS Stock API. supported version: v1"}


@app.get("/health", response_model=HealthCheckResponse)
async def health_check():
    """
    Health check endpoint for monitoring service health.

    Returns:
        HealthCheckResponse: Service health status including component checks
    """
    health_checker = HealthChecker()

    # Check MongoDB
    db_client = await db_helper.get_client_async()
    mongodb_health = await health_checker.check_mongodb(db_client)

    # Check Dapr sidecar (required for state store and pub/sub)
    dapr_sidecar_health = await health_checker.check_dapr_sidecar()

    # Check Dapr state store (used for idempotent message processing)
    dapr_statestore_health = await health_checker.check_dapr_state_store(
        store_name="statestore", test_key="health-check-stock"
    )

    # Check scheduler status
    from app.dependencies.get_scheduler import get_scheduler

    scheduler = get_scheduler()
    scheduler_health = ComponentHealth(
        status=HealthStatus.HEALTHY if scheduler and scheduler.get_status()["running"] else HealthStatus.UNHEALTHY,
        message="Scheduler is running" if scheduler and scheduler.get_status()["running"] else "Scheduler not running",
        details=scheduler.get_status() if scheduler else None,
    )

    # Build health check response
    checks = {
        "mongodb": mongodb_health,
        "dapr_sidecar": dapr_sidecar_health,  # Required for statestore and pub/sub subscription
        "dapr_statestore": dapr_statestore_health,  # Used for event deduplication
        "snapshot_scheduler": scheduler_health,  # Snapshot scheduler status
    }

    overall_status = health_checker.determine_overall_status(checks)

    return HealthCheckResponse(status=overall_status, service="stock", version="1.0.0", checks=checks)


# Application startup event handler
async def startup_event():
    """
    Executes when the application starts.
    Sets up database connections and logs system information.

    This function is registered to run when FastAPI starts up
    and handles all necessary initialization tasks.
    """
    logger.info("Starting up the application")
    logger.info(f"Operating system: {platform.platform()}")
    logger.info(f"Host name: {platform.node()}")
    logger.info(f"Python version: {platform.python_version()}")

    # Set the MongoDB URI from settings and establish a connection
    logger.info("Setting up the MongoDB URI")
    db_helper.MONGODB_URI = settings.MONGODB_URI

    # Bring existing tenants up to the declared collections and indexes. Tenant
    # setup otherwise runs only from POST /tenants, so a new index never reached
    # a tenant that already existed. Additive (nothing dropped or changed) and in
    # the background, so it neither blocks nor fails startup.
    if settings.INDEX_ENSURE_ON_STARTUP:
        from kugel_common.database.index_startup import start_index_ensure_in_background

        from app.database import database_setup

        start_index_ensure_in_background(
            service_name="stock",
            db_name_prefix=settings.DB_NAME_PREFIX,
            execute=database_setup.execute,
        )
    db_client = await db_helper.get_client_async()
    try:
        server_info = await db_client.server_info()
        logger.info(server_info)
    except Exception as e:
        logger.error(f"Error connecting to the database: {e}")
        raise e

    # Resolves failing records the redelivery left behind and resends missed notices (#230)
    dead_letter_sweeper.start()

    # Initialize and start the snapshot scheduler
    logger.info("Initializing snapshot scheduler...")
    scheduler = MultiTenantSnapshotScheduler()
    set_scheduler(scheduler)  # Set it for dependency injection
    try:
        await scheduler.initialize(get_db_from_tenant)
        logger.info("Snapshot scheduler initialized successfully")
    except Exception as e:
        logger.error(f"Failed to initialize snapshot scheduler: {e}")
        # Don't fail the startup, just log the error

    # Start the alert service
    logger.info("Starting alert service...")
    set_alert_service(alert_service)  # Set it for dependency injection
    alert_service.start()
    logger.info("Alert service started successfully")


# Application shutdown event handler
async def close_event():
    """
    Executes when the application shuts down.
    Ensures proper cleanup of resources like database connections.

    This function is registered to run when FastAPI is shutting down
    and handles all necessary cleanup tasks.
    """
    logger.info("closing the application")
    from kugel_common.database.index_startup import stop_index_ensure_async

    await stop_index_ensure_async()
    await dead_letter_sweeper.stop()

    # Before the database closes under them (#350)
    replays, notices = await asyncio.gather(wait_for_background_replays(), wait_for_notices())
    if replays or notices:
        logger.warning(f"Stopping with {replays} bulk replays and {notices} dead-letter notices unfinished")

    # Stop the alert service
    logger.info("Stopping alert service...")
    await alert_service.stop()
    set_alert_service(None)  # Clear the alert service instance

    # Shutdown the snapshot scheduler
    logger.info("Shutting down snapshot scheduler...")
    from app.dependencies.get_scheduler import get_scheduler

    scheduler = get_scheduler()
    if scheduler:
        scheduler.shutdown()
        set_scheduler(None)  # Clear the scheduler instance

    # Close the state store manager
    logger.info("closing state store manager...")
    await state_store_manager.close()

    logger.info("Flushing request log buffer")
    from kugel_common.middleware.request_log_buffer import get_request_log_buffer
    await get_request_log_buffer().shutdown()

    # Close the database connection
    logger.info("close database connection for all tenants...")
    await db_helper.close_client_async()

    # add close tasks here
    logger.info("Application closed")


