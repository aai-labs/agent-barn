from fastapi import FastAPI, Response
from fastapi_injector import attach_injector
from injector import Injector
from prometheus_client import REGISTRY

import api.domains.agents.models
import api.domains.conversations.models
import api.domains.file_sync.models
import api.domains.organizations.models
import api.domains.sync_provider.models  # noqa: F401
from api.core.config import Config
from api.core.metrics import CONTENT_TYPE_LATEST, render_metrics, setup_http_metrics
from api.core.utils import create_injector
from api.domains.agent_memory.runtime_settings_routes import MEMORY_RUNTIME_PREFIX, memory_runtime_settings_router
from api.domains.agent_tasks.agent_routes import agent_task_router
from api.domains.agents.command_check_routes import command_check_router
from api.domains.artifacts.runtime_routes import router as artifact_runtime_router
from api.domains.chat_grants.agent_routes import agent_chat_grant_router
from api.domains.communications.bot_conversation_routes import bot_conversation_router
from api.domains.communications.listen_in_routes import listen_in_router
from api.domains.custom_api.agent_routes import agent_custom_api_router
from api.domains.file_sync.ingest_routes import file_sync_ingest_router
from api.domains.ingest.routes import ingest_router
from api.domains.slack_links.agent_routes import agent_slack_link_router
from api.domains.workflows.agent_routes import agent_workflow_router
from api.domains.workflows.runtime_routes import router as workflow_runtime_router


def create_internal_app(injector: Injector | None = None):
    """The Internal API: routes for callers inside the cluster, which no ingress reaches.

    Each caller has its own application and credential: Agents report through Ingest with
    their ingest key, and Hindsight reads its settings with its service key.
    """
    if injector is None:
        injector = create_injector()

    app = FastAPI()
    subapi = FastAPI()

    subapi.include_router(ingest_router)
    subapi.include_router(agent_task_router)
    subapi.include_router(command_check_router)
    subapi.include_router(listen_in_router)
    subapi.include_router(bot_conversation_router)
    subapi.include_router(agent_chat_grant_router)
    subapi.include_router(agent_slack_link_router)
    subapi.include_router(file_sync_ingest_router)
    subapi.include_router(agent_workflow_router)
    subapi.include_router(agent_custom_api_router)
    # Agents still call these two on the product API, which keeps them until every Agent
    # has restarted with this server's address.
    subapi.include_router(artifact_runtime_router)
    subapi.include_router(workflow_runtime_router)

    app.mount("/ingest/v1", subapi)

    if injector.get(Config).memory_runtime_service_key:
        memory_runtime = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        memory_runtime.include_router(memory_runtime_settings_router)
        attach_injector(memory_runtime, injector)
        app.mount(MEMORY_RUNTIME_PREFIX, memory_runtime)

    http_registry = setup_http_metrics(subapi)

    @app.get("/metrics")
    async def metrics():
        # The tool-call counter lives in this process's default registry; the
        # probe gauges are refreshed and exposed by the main app only.
        return Response(
            content=render_metrics(REGISTRY, http_registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    attach_injector(app, injector)
    attach_injector(subapi, injector)

    return app
