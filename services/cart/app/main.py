# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
# Logging is configured before the other imports, so that what they log on import is kept.
# ruff: noqa: E402

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from logging import getLogger
import platform
import os

from kugel_common.utils.logging_setup import configure_logging

# Load logging configuration from external file
logging_conf_path = os.path.join(os.path.dirname(__file__), "logging.conf")
configure_logging(logging_conf_path)
logger = getLogger(__name__)
logger.info("Application started")
logger_request = getLogger("requestLogger")

# Import the required application modules after the logger is configured
from kugel_common.database import database as db_helper
from kugel_common.middleware.log_requests import log_requests
from kugel_common.middleware.http_compression import (
    add_gzip_response_middleware,
    add_request_decompression_middleware,
)
from kugel_common.middleware.request_body_limit import add_request_body_limit_middleware
from kugel_common.middleware.unhandled_error import add_unhandled_error_middleware
from app.middleware.snapshot_envelope import SnapshotEnvelopePeelMiddleware
from app.exceptions.cart_error_codes import CartErrorCode
from kugel_common.exceptions import register_exception_handlers
from kugel_common.schemas.health import HealthCheckResponse, HealthStatus, ComponentHealth
from kugel_common.utils.health_check import HealthChecker
from kugel_common.config.service_urls import verify_service_urls
from app.config.settings import settings
from app.api.v1.cart import router as v1_cart_router
from app.api.v1.tran import router as v1_tran_router
from app.api.v1.tenant import router as v1_tenant_router
from app.api.v1.cache import router as v1_cache_router
from kugel_common.utils.log_utils import describe_exception, describe_exception_for_response
from app.cron.republish_undelivery_message import (
    start_republish_undelivered_tranlog_job,
    shutdown_republish_undelivered_tranlog_job,
    scheduler as republish_scheduler,
)

# Create a FastAPI instance with documentation endpoints enabled
# Inter-service URL settings this service actually reads. Verified during
# startup so a deployment that omits one fails here instead of serving
# traffic that dies on a localhost default three retries later (#159).
REQUIRED_SERVICE_URLS = [
    "BASE_URL_TERMINAL",
    "BASE_URL_MASTER_DATA",
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    verify_service_urls("cart", REQUIRED_SERVICE_URLS, advisory=["TOKEN_URL"])
    await startup_event()
    # Build the master-data cache backend once and keep it on app.state so the
    # DI layer can share a single DaprClientHelper across all requests. When
    # caching is disabled, expose None so repositories bypass the cache (the
    # enable/disable decision lives here, keeping the repository base class free
    # of any app-specific config).
    from kugel_common.utils.cache.dapr_state_cache_backend import (
        DaprStateCacheBackend,
    )
    from app.config.settings_cart import cart_settings

    if cart_settings.MASTER_DATA_CACHE_ENABLED:
        app.state.master_cache_backend = DaprStateCacheBackend(store_name=cart_settings.MASTER_DATA_CACHE_STATE_STORE)
        logger.info(
            "master-data cache backend initialized: store=%s",
            cart_settings.MASTER_DATA_CACHE_STATE_STORE,
        )
    else:
        app.state.master_cache_backend = None
        logger.info("master-data cache disabled (MASTER_DATA_CACHE_ENABLED=False)")

    # Snapshot signing is a startup requirement, not a feature that degrades
    # (issues #148 / #192). A cart the client carries is held nowhere else, so a
    # process that cannot sign cannot hand one back - it would take the cart with
    # it. Refusing to start is the only honest response; this raises.
    from app.services.snapshot_service import require_snapshot_signer

    require_snapshot_signer()
    try:
        yield
    finally:
        if getattr(app.state, "master_cache_backend", None) is not None:
            await app.state.master_cache_backend.close()
        await close_event()


app = FastAPI(lifespan=lifespan, docs_url="/docs", redoc_url="/redoc")

# Enable remote debugging if debug mode is enabled in settings
IS_DEBUG = settings.DEBUG.lower() == "true"
if IS_DEBUG:
    import debugpy

    debug_port = settings.DEBUG_PORT
    debugpy.listen(("0.0.0.0", debug_port))
    logger.debug(f"Debugging enabled on port {debug_port}")
    debugpy.wait_for_client()

# Include API routers with appropriate version prefixes
app.include_router(v1_cart_router, prefix="/api/v1")
app.include_router(v1_tran_router, prefix="/api/v1")
app.include_router(v1_tenant_router, prefix="/api/v1")
app.include_router(v1_cache_router, prefix="/api/v1")

# Add a middleware to log all HTTP requests to the cart service
app.middleware("http")(log_requests("cart"))

# Client-carried cart phase 2 (issue #156): peel the wrapped request snapshot
# envelope onto scope["cart_snapshot"] and forward the inner payload. Registered
# after log_requests so it runs OUTSIDE it — the request log observes only the
# peeled payload, not the (large) carried snapshot (NFR-005 / issue #155).
# The peel buffers the whole body and runs ahead of the route's dependencies, so
# it reads under the same ceiling as the decompression middleware (issue #195):
# an uncompressed body must not slip past a limit a compressed one is held to.
app.add_middleware(
    SnapshotEnvelopePeelMiddleware,
    max_bytes=settings.MAX_REQUEST_BODY_BYTES,
    error_code=CartErrorCode.REQUEST_BODY_TOO_LARGE,
)

# Accept compressed request bodies (issue #156, FR-009). Registered after the
# peel middleware so it runs OUTSIDE it: the peel JSON-parses the body, and a
# still-compressed body would not parse — it would look like a legacy request
# with no snapshot and silently take the cache-authoritative path.
add_request_decompression_middleware(
    app,
    max_bytes=settings.MAX_REQUEST_BODY_BYTES,
    error_code=CartErrorCode.REQUEST_BODY_TOO_LARGE,
)

# Compress responses for clients that send Accept-Encoding: gzip.
# Registered after log_requests so compression runs outermost and the
# request log still observes the uncompressed body.
add_gzip_response_middleware(app)

# Bound the request body cart will hold (issue #195). Registered LAST so it runs
# OUTERMOST: FastAPI reads the body before it resolves a route's dependencies, so
# a body that never reaches the peel - a non-JSON content type, any method - was
# still buffered in full for an unauthenticated caller. Cart's own ceiling
# governs, so the wire size and the expanded size are held to one number.
add_request_body_limit_middleware(
    app,
    max_bytes=settings.MAX_REQUEST_BODY_BYTES,
    error_code=CartErrorCode.REQUEST_BODY_TOO_LARGE,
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
# bypassed it: the request-body 413 (issue #195) and cart's compressed-body
# 413 / 415 / 400. A browser is handed an opaque network failure rather than
# the status it actually got, so a client cannot tell a permanent 413 (split
# the payload) from a transient error (retry).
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
# The origins come from CORS_ALLOW_ORIGINS: any, unless a deployment names its
# own front ends (issue #199).
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allow_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register global exception handlers for consistent error responses
register_exception_handlers(app)


@app.get("/")
async def root():
    """
    Root endpoint that returns a welcome message and API version information.

    Returns:
        dict: A message indicating the service name and supported API versions
    """
    return {"message": "Welcome to Kugel-POS Cart API. supoorted version: v1"}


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

    # Check Dapr state store (cart uses cartstore for caching)
    dapr_statestore_health = await health_checker.check_dapr_state_store(
        store_name="cartstore", test_key="health-check-cart"
    )

    # Check Dapr pub/sub (cart publishes to tranlog topic)
    dapr_pubsub_health = await health_checker.check_dapr_pubsub(
        pubsub_name="pubsub-tranlog-report", topic="topic-tranlog"
    )

    # Check background jobs (republish scheduler)
    try:
        scheduler_running = republish_scheduler.running
        scheduler_jobs = len(republish_scheduler.get_jobs())
        background_jobs_health = ComponentHealth(
            status=HealthStatus.HEALTHY if scheduler_running and scheduler_jobs > 0 else HealthStatus.UNHEALTHY,
            details={
                "scheduler_running": scheduler_running,
                "job_count": scheduler_jobs,
                "job_names": [job.id for job in republish_scheduler.get_jobs()] if scheduler_running else [],
            },
            error=None if scheduler_running and scheduler_jobs > 0 else "Scheduler not running or no jobs scheduled",
        )
    except Exception as e:
        # The health response is public: the type only; the log has the rest (#318)
        logger.warning(f"Failed to check scheduler status: {describe_exception(e)}")
        background_jobs_health = ComponentHealth(
            status=HealthStatus.UNHEALTHY,
            details={"error": describe_exception_for_response(e)},
            error=f"Failed to check scheduler status: {describe_exception_for_response(e)}",
        )

    # Build health check response
    checks = {
        "mongodb": mongodb_health,
        "dapr_sidecar": dapr_sidecar_health,  # Required for cartstore and pub/sub
        "dapr_cartstore": dapr_statestore_health,  # Active state store for caching
        "dapr_pubsub_tranlog": dapr_pubsub_health,  # Publishes transaction logs
        "background_jobs": background_jobs_health,
    }

    overall_status = health_checker.determine_overall_status(checks)

    return HealthCheckResponse(status=overall_status, service="cart", version="1.0.0", checks=checks)


# Event handler function for application startup
async def startup_event():
    """
    Application startup event handler that initializes connections and logs system information.

    This function runs when the FastAPI app starts and sets up the required connections
    and configurations before the app starts accepting requests.
    """
    logger.info("Starting up the application")
    logger.info(f"Operating system: {platform.platform()}")
    logger.info(f"Host name: {platform.node()}")
    logger.info(f"Python version: {platform.python_version()}")

    # Configure MongoDB connection using settings from config
    logger.info("Set MongoDB URI")
    db_helper.MONGODB_URI = settings.MONGODB_URI

    # Bring existing tenants up to the declared collections and indexes. Tenant
    # setup otherwise runs only from POST /tenants, so a new index never reached
    # a tenant that already existed. Additive (nothing dropped or changed) and in
    # the background, so it neither blocks nor fails startup.
    if settings.INDEX_ENSURE_ON_STARTUP:
        from kugel_common.database.index_startup import start_index_ensure_in_background

        from app.database import database_setup

        start_index_ensure_in_background(
            service_name="cart",
            db_name_prefix=settings.DB_NAME_PREFIX,
            execute=database_setup.execute,
        )

    # start scheduler
    logger.info("Starting the scheduler for republishing undelivered tranlog messages")
    await start_republish_undelivered_tranlog_job()


# Event handler function for application shutdown
async def close_event():
    """
    Application shutdown event handler that properly closes connections.

    This function runs when the FastAPI app is shutting down and ensures
    that all connections are closed properly to prevent resource leaks.
    """
    logger.info("closing the application")
    from kugel_common.database.index_startup import stop_index_ensure_async

    await stop_index_ensure_async()

    logger.info("Flushing request log buffer")
    from kugel_common.middleware.request_log_buffer import get_request_log_buffer

    await get_request_log_buffer().shutdown()

    # Stop the job before closing the client: a run in between would open a
    # new client that nothing closes.
    logger.info("Stopping the scheduler for republishing undelivered tranlog messages")
    await shutdown_republish_undelivered_tranlog_job()

    logger.info("Closing the database connection")
    await db_helper.close_client_async()

    # Close all HTTP client pools to prevent resource leaks
    logger.info("Closing all HTTP client pools")
    from kugel_common.utils.http_client_helper import close_all_clients

    await close_all_clients()

    # Close Dapr state store session
    logger.info("Closing Dapr state store session")
    from app.utils.dapr_statestore_session_helper import close_dapr_statestore_session

    await close_dapr_statestore_session()

    # Close gRPC channels
    logger.info("Closing gRPC channels")
    from app.utils.grpc_channel_helper import close_master_data_grpc_channels

    await close_master_data_grpc_channels()

    # add shutdown tasks here
    logger.info("Application closed")
