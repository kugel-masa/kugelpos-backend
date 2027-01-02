# Copyright 2025 masa@kugel  # # Licensed under the Apache License, Version 2.0 (the "License");  # you may not use this file except in compliance with the License.  # You may obtain a copy of the License at  # #     http://www.apache.org/licenses/LICENSE-2.0  # # Unless required by applicable law or agreed to in writing, software  # distributed under the License is distributed on an "AS IS" BASIS,  # WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.  # See the License for the specific language governing permissions and  # limitations under the License.
from contextlib import asynccontextmanager

from fastapi import FastAPI, status, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exception_handlers import RequestValidationError
from logging import getLogger
import platform
import os

from kugel_common.utils.logging_setup import configure_logging

# Load logging configuration from the config file
logging_conf_path = os.path.join(os.path.dirname(__file__), "logging.conf")
configure_logging(logging_conf_path)
logger = getLogger(__name__)
logger.info("Application started")

# Import the required application modules after the logger is configured  # to ensure proper logging for all imported modules
from kugel_common.database import database as db_helper
from kugel_common.middleware.log_requests import log_requests
from kugel_common.middleware.http_compression import add_gzip_response_middleware
from kugel_common.middleware.request_body_limit import add_request_body_limit_middleware
from kugel_common.middleware.unhandled_error import add_unhandled_error_middleware
from kugel_common.exceptions.error_codes import ErrorCode
from kugel_common.schemas.api_response import ApiResponse
from kugel_common.schemas.health import HealthCheckResponse, HealthStatus, ComponentHealth
from kugel_common.utils.health_check import HealthChecker
from kugel_common.exceptions import register_exception_handlers
from kugel_common.config.service_urls import verify_service_urls
from app.config.settings import settings
from app.api.v1.tenant import router as v1_tenant_router
from app.api.v1.terminal import router as v1_terminal_router
from app.api.v1.auth import router as v1_auth_router
from kugel_common.utils.log_utils import describe_exception, describe_exception_for_response
from app.cron.republish_undelivery_message import (
    start_republish_undelivered_terminallog_job,
    shutdown_republish_undelivered_terminallog_job,
    scheduler as republish_scheduler,
)

# Create a FastAPI instance with API documentation URLs configured
# Inter-service URL settings this service actually reads. Verified during
# startup so a deployment that omits one fails here instead of serving
# traffic that dies on a localhost default three retries later (#159).
REQUIRED_SERVICE_URLS = [
    "BASE_URL_MASTER_DATA",
    "BASE_URL_CART",
    "BASE_URL_REPORT",
    "BASE_URL_JOURNAL",
    "BASE_URL_STOCK",
    "BASE_URL_TERMINAL",
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    verify_service_urls("terminal", REQUIRED_SERVICE_URLS, advisory=["TOKEN_URL"])
    await startup_event()
    yield
    await close_event()


app = FastAPI(lifespan=lifespan, docs_url="/docs", redoc_url="/redoc")

# Enable remote debugging if DEBUG environment variable is set to "true"  # This allows attaching a debugger to the running application
IS_DEBUG = settings.DEBUG.lower() == "true"
if IS_DEBUG:
    import debugpy

    debug_port = settings.DEBUG_PORT
    debugpy.listen(("0.0.0.0", debug_port))
    logger.debug(f"Debugging enabled on port {debug_port}")
    debugpy.wait_for_client()


# Include the API routers with versioned prefixes  # This enables API versioning and proper routing of requests
app.include_router(v1_tenant_router, prefix="/api/v1")
app.include_router(v1_terminal_router, prefix="/api/v1")
app.include_router(v1_auth_router, prefix="/api/v1")

# Add middleware to log all HTTP requests to the application
app.middleware("http")(log_requests("terminal"))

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
# The origins come from CORS_ALLOW_ORIGINS: any, unless a deployment names its
# own front ends (issue #199).
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allow_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register global exception handlers to ensure consistent error responses
register_exception_handlers(app)


@app.get("/")
async def root():
    """
    Root endpoint that provides basic API information
    Returns a welcome message and supported API versions
    """
    return {"message": "Welcome to Kugel-POS Terminal API. supoorted version: v1"}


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

    # Check Dapr sidecar (required for pub/sub)
    dapr_sidecar_health = await health_checker.check_dapr_sidecar()

    # Check Dapr pub/sub for cash log events
    dapr_pubsub_cashlog_health = await health_checker.check_dapr_pubsub(
        pubsub_name="pubsub-cashlog-report", topic="topic-cashlog"
    )

    # Check Dapr pub/sub for open/close log events
    dapr_pubsub_opencloselog_health = await health_checker.check_dapr_pubsub(
        pubsub_name="pubsub-opencloselog-report", topic="topic-opencloselog"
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
        "dapr_sidecar": dapr_sidecar_health,  # Required for pub/sub publishing
        "dapr_pubsub_cashlog": dapr_pubsub_cashlog_health,  # Publishes cash in/out events
        "dapr_pubsub_opencloselog": dapr_pubsub_opencloselog_health,  # Publishes terminal open/close events
        "background_jobs": background_jobs_health,
    }

    overall_status = health_checker.determine_overall_status(checks)

    return HealthCheckResponse(
        status=overall_status,
        service="terminal",
        version="1.0.0",  # TODO: Get from __about__.py or settings
        checks=checks,
    )


# Application startup event handler
async def startup_event():
    """
    Executes when the application starts
    Initializes connections and logs system information
    """
    logger.info("Starting up the application")
    logger.info(f"Operating system: {platform.platform()}")
    logger.info(f"Host name: {platform.node()}")
    logger.info(f"Python version: {platform.python_version()}")

    # Initialize MongoDB connection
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
            service_name="terminal",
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

    # Start the republish job for undelivered terminal log messages
    await start_republish_undelivered_terminallog_job()
    logger.info("Started republish job for undelivered terminal log messages")


# Application shutdown event handler
async def close_event():
    """
    Executes when the application is shutting down
    Closes database connections and performs cleanup
    """
    logger.info("closing the application")
    from kugel_common.database.index_startup import stop_index_ensure_async

    await stop_index_ensure_async()

    # Shutdown the republish job for undelivered terminal log messages
    await shutdown_republish_undelivered_terminallog_job()
    logger.info("Shutdown republish job for undelivered terminal log messages")

    logger.info("Flushing request log buffer")
    from kugel_common.middleware.request_log_buffer import get_request_log_buffer
    await get_request_log_buffer().shutdown()

    logger.info("Closing the database connection")
    await db_helper.close_client_async()

    # Add additional cleanup tasks here if needed
    logger.info("Application closed")


