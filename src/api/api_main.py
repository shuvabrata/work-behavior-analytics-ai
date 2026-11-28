import asyncio
from contextlib import asynccontextmanager
import time
from typing import AsyncGenerator, Callable, Awaitable
from uuid import uuid4

import aio_pika
from fastapi import Depends, FastAPI, Request, Response

from api.ai_agent.chains.catalog_context import build_catalog_context
from api.api import endpoints
from api.api.activity.v1.router import router as activity_v1_router
from api.api.admin_users.v1.router import router as admin_users_v1_router
from api.api.auth.v1.router import router as auth_v1_router
from api.api.chats.v1.router import router as chats_v1_router
from api.api.commands.v1.router import router as commands_v1_router
from api.api.connectors.v1.router import router as connectors_v1_router
from api.api.connectors.v1.service import sync_github_mcp_env_status
from api.api.graph.v1.router import router as graph_v1_router
from api.api.graph_themes.v1.router import router as graph_themes_v1_router
from api.api.queries.v1.router import router as queries_v1_router
from api.api.search.v1.persons_router import router as persons_v1_router
from api.api.search.v1.router import router as search_v1_router
from api.api.settings.v1.router import router as settings_v1_router
from api.auth.dependencies import require_admin, require_user
from api.common.neo4j_driver import close_driver
from api.db.session import ASYNC_SESSION_LOCAL
from api.runtime_settings import load_db_overrides_from_session
from api.scheduler import scheduler_loop
from api.settings import settings
from common.logger import logger, LogContext
from common.messaging.settings_events import listen_for_settings_changed


# Module-level RabbitMQ connection reference — opened in lifespan startup,
# closed in lifespan shutdown.  Used by the settings API to publish events.
_rabbitmq_connection: aio_pika.RobustConnection | None = None  # pylint: disable=invalid-name


def get_rabbitmq_connection() -> aio_pika.RobustConnection | None:
    """Return the current RabbitMQ connection (may be ``None``)."""
    return _rabbitmq_connection


async def _on_settings_changed(changed_keys: list[str]) -> None:
    """Callback invoked when a ``settings.changed`` event is received.

    Refreshes the local runtime settings cache from the DB.
    """
    try:
        async with ASYNC_SESSION_LOCAL() as db:
            await load_db_overrides_from_session(db)
        logger.info(f"Runtime settings cache refreshed after settings.changed event: keys={changed_keys}")
    except Exception:  # pylint: disable=broad-except
        logger.warning(
            "Failed to refresh runtime settings cache after event: "
            "keeping last known good snapshot",
            exc_info=True,
        )


@asynccontextmanager
async def lifespan(_app_instance: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: startup initialisation and shutdown cleanup."""
    # ── Startup ──────────────────────────────────────────────────────────
    global _rabbitmq_connection  # noqa: PLW0603

    logger.info(
        "[Startup] feature_flags "
        f"github_mcp_enabled={settings.GITHUB_MCP_ENABLED} "
        f"github_mcp_server_url={settings.GITHUB_MCP_SERVER_URL}"
    )

    # 1. Load DB overrides into the runtime settings cache.
    try:
        async with ASYNC_SESSION_LOCAL() as db:
            await load_db_overrides_from_session(db)
        logger.info("[Startup] Runtime settings loaded from DB")
    except Exception:  # pylint: disable=broad-except
        logger.warning(
            "[Startup] Failed to load runtime settings from DB — "
            "using env/default values",
            exc_info=True,
        )

    # 1.2 Warm the agent query catalog reference block. Best-effort: a malformed
    # catalog must not become a hard boot dependency, and the module global
    # self-heals on the first request.
    try:
        build_catalog_context()
        logger.info("[Startup] Agent query catalog reference block rendered")
    except Exception:  # pylint: disable=broad-except
        logger.warning(
            "[Startup] Failed to render the agent query catalog reference block "
            "— will retry on first request",
            exc_info=True,
        )

    # 1.1 Sync the env-configured GitHub MCP Server connector status.
    try:
        async with ASYNC_SESSION_LOCAL() as db:
            await sync_github_mcp_env_status(db)
    except Exception:  # pylint: disable=broad-except
        logger.warning(
            "[Startup] Failed to sync github_mcp connector status from env",
            exc_info=True,
        )

    # 2. Connect to RabbitMQ and start the runtime config listener.
    try:
        _rabbitmq_connection = await aio_pika.connect_robust(
            settings.RABBITMQ_URL
        )
        # Start the listener as a background task.
        listener_task = asyncio.ensure_future(
            listen_for_settings_changed(
                connection=_rabbitmq_connection,
                on_event=_on_settings_changed,
                instance_id="app",
            )
        )
        logger.info("[Startup] RabbitMQ runtime config listener started")
    except Exception:  # pylint: disable=broad-except
        logger.warning(
            "[Startup] Failed to start RabbitMQ runtime config listener — "
            "settings changes will apply on next container restart",
            exc_info=True,
        )
        _rabbitmq_connection = None
        listener_task = None

    # 3. Start the scheduler loop.
    _scheduler_instance_id = str(uuid4())
    scheduler_task = asyncio.ensure_future(
        scheduler_loop(_scheduler_instance_id, settings.SCHEDULER_TICK_MINUTES)
    )
    logger.info(
        f"[Startup] Scheduler started instance_id={_scheduler_instance_id} tick_minutes="
        f"{settings.SCHEDULER_TICK_MINUTES}"
    )

    yield  # ── Application runs here ────────────────────────────────────

    # ── Shutdown ─────────────────────────────────────────────────────────
    # Stop the scheduler first so no new scans fire during shutdown.
    scheduler_task.cancel()
    try:
        await scheduler_task
    except asyncio.CancelledError:
        pass
    logger.info("[Shutdown] Scheduler stopped")

    if listener_task is not None:
        listener_task.cancel()
        try:
            await listener_task
        except asyncio.CancelledError:
            pass
        logger.info("[Shutdown] RabbitMQ runtime config listener stopped")

    if _rabbitmq_connection is not None and not _rabbitmq_connection.is_closed:
        await _rabbitmq_connection.close()
        logger.info("[Shutdown] RabbitMQ connection closed")

    close_driver()
    logger.info("[Shutdown] Neo4j driver connection closed")


app = FastAPI(
    lifespan=lifespan,
    swagger_ui_parameters={
        "persistAuthorization": True,
    },
)


@app.middleware("http")
async def add_request_context(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    request_id = request.headers.get("x-request-id") or str(uuid4())
    start_time = time.time()
    with LogContext(request_id=request_id):
        try:
            response = await call_next(request)
        except Exception as exc:
            duration_ms = (time.time() - start_time) * 1000
            logger.exception(
                "[HTTP] request_failed "
                f"method={request.method} path={request.url.path} "
                f"duration_ms={round(duration_ms, 2)}"
            )
            raise

        duration_ms = (time.time() - start_time) * 1000
        logger.info(
            "[HTTP] request_complete "
            f"method={request.method} path={request.url.path} "
            f"status={response.status_code} duration_ms={round(duration_ms, 2)}"
        )
        response.headers["X-Request-ID"] = request_id
        return response

app.include_router(endpoints.router, prefix="/api")
app.include_router(chats_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(graph_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(connectors_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(queries_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(search_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(persons_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(commands_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(settings_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(graph_themes_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(activity_v1_router, prefix="/api/v1", dependencies=[Depends(require_user)])
app.include_router(
    admin_users_v1_router, prefix="/api/v1", dependencies=[Depends(require_admin)]
)
# The auth router declares its own per-route roles; /me carries require_user,
# while login/callback are public and logout/token read the session cookie.
app.include_router(auth_v1_router, prefix="/api/v1")
