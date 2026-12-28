import logging
import traceback
from contextlib import asynccontextmanager
from typing import Annotated

import anyio.to_thread
from fastapi import FastAPI, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi_injector import Injected, attach_injector
from injector import Injector
from prometheus_client import REGISTRY
from sqlmodel import Session, select

from api.core.config import Config, get_config
from api.core.metrics import (
    CONTENT_TYPE_LATEST,
    PROBE_REGISTRY,
    refresh_agents_in_error,
    refresh_database_gauge,
    refresh_openrouter_credits,
    render_metrics,
    setup_http_metrics,
)
from api.core.utils import create_injector
from api.domains.activity.routes import activity_router
from api.domains.agent_memory.platform_routes import platform_memory_router
from api.domains.agent_memory.routes import agent_memory_router, memory_grants_router, organization_memory_router
from api.domains.agent_memory.runtime_settings_routes import MEMORY_RUNTIME_PREFIX, memory_runtime_settings_router
from api.domains.agent_schedules.routes import agent_schedules_router
from api.domains.agent_settings.platform_routes import platform_default_model_router, platform_idle_autostop_router
from api.domains.agent_settings.routes import agent_settings_router
from api.domains.agent_sizes.routes import (
    organization_agent_sizes_router,
    platform_agent_sizes_router,
    platform_organization_agent_sizes_router,
)
from api.domains.agent_storage_sizes.routes import (
    organization_agent_storage_sizes_router,
    platform_agent_storage_sizes_router,
    platform_organization_agent_storage_sizes_router,
)
from api.domains.agent_tasks.routes import agent_tasks_router, tasks_router
from api.domains.agent_webhooks.routes import agent_webhook_ingress_router, agent_webhooks_router
from api.domains.agents.platform_routes import platform_agents_router
from api.domains.agents.routes import agents_router
from api.domains.agents.service import AgentService
from api.domains.anomalies.routes import anomalies_router, platform_anomalies_router
from api.domains.api_keys.routes import router as api_keys_router
from api.domains.artifacts.routing import router as agent_artifacts_router
from api.domains.auth.routes import auth_router
from api.domains.billing.routes import (
    billing_router,
    platform_billing_router,
    platform_billing_settings_router,
    stripe_webhook_router,
)
from api.domains.business_value.routes import business_value_router
from api.domains.communications.metrics import refresh_communication_metrics
from api.domains.communications.operations import CommunicationOperationalRepository
from api.domains.communications.routes import communications_router
from api.domains.communications.runtime_webhook_routes import runtime_provider_webhook_router
from api.domains.connected_apps.routes import connected_apps_router, oauth_metadata_router, oauth_router
from api.domains.conversations.routes import conversations_router
from api.domains.costs.platform_routes import platform_costs_router
from api.domains.costs.routes import costs_router
from api.domains.custom_api.routes import custom_api_router
from api.domains.decisions.routes import platform_decisions_router
from api.domains.discovery.routes import router as discovery_router
from api.domains.environment_health.routes import platform_environment_health_router
from api.domains.events.routes import event_delivery_monitor_router
from api.domains.file_sync.routes import agent_file_sync_router
from api.domains.inbound_mcp.routes import mcp_router
from api.domains.integrations.google_oauth.routes import integrations_router
from api.domains.integrations.microsoft_oauth.routes import microsoft_callback_router, sharepoint_sign_in_router
from api.domains.llm_providers.lookup import OpenRouterKeyLookup
from api.domains.llm_providers.routes import platform_llm_providers_router
from api.domains.mcp_servers.routes import agent_mcp_servers_router, mcp_oauth_callback_router, mcp_servers_router
from api.domains.onboarding.routes import onboarding_router, platform_trial_settings_router
from api.domains.organizations.routes import org_router, platform_org_router, platform_organization_settings_router
from api.domains.platform_admin.routes import platform_stats_router
from api.domains.platform_usage.routes import platform_usage_router
from api.domains.playbooks.platform_routes import platform_playbooks_router
from api.domains.playbooks.routes import agent_playbook_extractions_router, playbook_extractions_router
from api.domains.rbac.seeder import RbacSeeder
from api.domains.resource_limits.routes import platform_resource_limits_router
from api.domains.resource_usage.platform_routes import platform_resource_usage_router
from api.domains.resource_usage.routes import agent_overview_router, resource_usage_router
from api.domains.restore_points.routes import restore_points_router
from api.domains.shared_credentials.routes import shared_credentials_router
from api.domains.shared_transcripts.routes import (
    platform_shared_transcripts_router,
    public_shared_transcripts_router,
    shared_transcripts_router,
)
from api.domains.skills.repository import SkillRepository
from api.domains.skills.routes import agent_skills_router, platform_skills_router, skills_router
from api.domains.skills.skill_seeder import seed_aai_cli_skills
from api.domains.slack_links.routes import slack_link_router
from api.domains.subscriptions.routes import (
    organization_subscription_router,
    platform_organization_tier_router,
    platform_subscription_router,
)
from api.domains.sync_provider.routes import sync_provider_callback_router, sync_provider_router
from api.domains.template_checks.routes import (
    agent_template_checks_router,
    platform_template_checks_router,
    template_checks_router,
)
from api.domains.templates.routes import platform_templates_router, templates_router
from api.domains.templates.service import TemplateService
from api.domains.tiers.routes import organization_tier_holds_router, platform_tiers_router, public_tiers_router
from api.domains.tool_calls.routes import tool_calls_router
from api.domains.users.organization_users.routes import member_router, platform_member_router
from api.domains.users.routes import users_router
from api.domains.users.service import UserService
from api.domains.web_chat.routes import web_chat_router
from api.domains.workflows.proposal_routes import router as workflow_proposals_router
from api.domains.workflows.routes import router as workflows_router
from api.domains.workflows.run_routes import router as workflow_runs_router
from api.domains.workflows.runtime_routes import router as workflow_runtime_router
from api.infrastructure.email.logging_utils import (
    log_email_delivery_disabled_warning,
)
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

logger = logging.getLogger(__name__)


def apply_thread_limit(config: Config) -> None:
    """Size the thread pool sync routes run on (see ``Config.api_thread_limit``).

    AnyIO's limiter belongs to the running event loop, so this runs at startup.
    """
    anyio.to_thread.current_default_thread_limiter().total_tokens = config.api_thread_limit


@asynccontextmanager
async def lifespan(_: FastAPI):
    config = get_config()
    apply_thread_limit(config)
    if not config.is_email_delivery_enabled:
        log_email_delivery_disabled_warning(logger)

    injector = create_injector()
    user_service = injector.get(UserService)

    try:
        injector.get(RbacSeeder).seed()
        user_service.ensure_default_platform_admin()

        seed_aai_cli_skills(injector.get(SkillRepository))
        injector.get(TemplateService).seed_predefined_templates()
    except Exception:
        logger.error("Error during startup bootstrap: %s", traceback.format_exc())
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error while initializing startup data",
        )

    yield


def create_app(injector: Injector | None = None):
    if injector is None:
        injector = create_injector()

    app_v1 = FastAPI(lifespan=lifespan)
    subapi = FastAPI(
        title="AgentBarn Product API",
        version="1.0.0",
        description=(
            "Supported v1 API for Organizations, Agents, Templates, Skills, activity, costs, "
            "account settings, and Platform administration. User-owned Personal API Keys "
            "use the Authorization: Bearer header and current User permissions. "
            "Start with /auth/context, /developer, or /discovery."
        ),
    )

    @subapi.get("/health")
    async def health_v1(
        db: Annotated[PostgresRepositoryDelegate, Injected(PostgresRepositoryDelegate)],
    ):
        try:
            with Session(db.engine) as session:
                session.exec(select(1))
            return {"status": "ok", "db": "connected"}
        except Exception:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"status": "error", "db": "disconnected"},
            )

    app_v1.mount("/api/v1", subapi)

    subapi.include_router(agents_router)
    subapi.include_router(custom_api_router)
    subapi.include_router(agent_webhooks_router)
    subapi.include_router(agent_schedules_router)
    subapi.include_router(mcp_router)
    subapi.include_router(oauth_router)
    subapi.include_router(agent_artifacts_router)
    subapi.include_router(workflows_router)
    subapi.include_router(workflow_runs_router)
    subapi.include_router(workflow_proposals_router)
    app_v1.include_router(workflow_runtime_router)
    app_v1.include_router(oauth_metadata_router)
    subapi.include_router(agent_settings_router)
    subapi.include_router(platform_default_model_router)
    subapi.include_router(platform_idle_autostop_router)
    subapi.include_router(anomalies_router)
    subapi.include_router(platform_memory_router)
    subapi.include_router(platform_llm_providers_router)
    subapi.include_router(platform_agent_sizes_router)
    subapi.include_router(platform_agent_storage_sizes_router)
    subapi.include_router(platform_tiers_router)
    subapi.include_router(platform_organization_tier_router)
    subapi.include_router(organization_tier_holds_router)
    subapi.include_router(public_tiers_router)
    subapi.include_router(organization_subscription_router)
    subapi.include_router(platform_subscription_router)
    subapi.include_router(platform_organization_agent_sizes_router)
    subapi.include_router(platform_organization_agent_storage_sizes_router)
    subapi.include_router(platform_agents_router)
    subapi.include_router(organization_agent_sizes_router)
    subapi.include_router(organization_agent_storage_sizes_router)
    subapi.include_router(platform_trial_settings_router)
    subapi.include_router(onboarding_router)
    subapi.include_router(billing_router)
    subapi.include_router(platform_billing_settings_router)
    subapi.include_router(platform_organization_settings_router)
    subapi.include_router(platform_billing_router)
    subapi.include_router(stripe_webhook_router)
    subapi.include_router(slack_link_router)
    subapi.include_router(agent_memory_router)
    subapi.include_router(memory_grants_router)
    subapi.include_router(organization_memory_router)
    subapi.include_router(auth_router)
    subapi.include_router(api_keys_router)
    subapi.include_router(connected_apps_router)
    subapi.include_router(business_value_router)
    subapi.include_router(conversations_router)
    subapi.include_router(communications_router)
    subapi.include_router(web_chat_router)
    subapi.include_router(shared_transcripts_router)
    subapi.include_router(public_shared_transcripts_router)
    subapi.include_router(platform_shared_transcripts_router)
    subapi.include_router(costs_router)
    subapi.include_router(platform_costs_router)
    subapi.include_router(platform_usage_router)
    subapi.include_router(discovery_router)
    subapi.include_router(event_delivery_monitor_router)
    subapi.include_router(platform_stats_router)
    subapi.include_router(platform_environment_health_router)
    subapi.include_router(org_router)
    subapi.include_router(platform_org_router)
    subapi.include_router(member_router)
    subapi.include_router(platform_member_router)
    subapi.include_router(shared_credentials_router)
    subapi.include_router(mcp_servers_router)
    subapi.include_router(agent_mcp_servers_router)
    subapi.include_router(mcp_oauth_callback_router)
    subapi.include_router(skills_router)
    subapi.include_router(agent_skills_router)
    subapi.include_router(platform_skills_router)
    subapi.include_router(agent_playbook_extractions_router)
    subapi.include_router(agent_tasks_router)
    subapi.include_router(tasks_router)
    subapi.include_router(playbook_extractions_router)
    subapi.include_router(platform_playbooks_router)
    subapi.include_router(platform_decisions_router)
    subapi.include_router(platform_anomalies_router)
    subapi.include_router(integrations_router)
    subapi.include_router(sharepoint_sign_in_router)
    subapi.include_router(microsoft_callback_router)
    subapi.include_router(sync_provider_router)
    subapi.include_router(sync_provider_callback_router)
    subapi.include_router(agent_file_sync_router)
    subapi.include_router(templates_router)
    subapi.include_router(platform_templates_router)
    subapi.include_router(platform_template_checks_router)
    subapi.include_router(template_checks_router)
    subapi.include_router(agent_template_checks_router)
    subapi.include_router(tool_calls_router)
    subapi.include_router(activity_router)
    subapi.include_router(resource_usage_router)
    subapi.include_router(agent_overview_router)
    subapi.include_router(platform_resource_usage_router)
    subapi.include_router(platform_resource_limits_router)
    subapi.include_router(restore_points_router)
    subapi.include_router(users_router)
    # This remains outside /api/v1 because Azure has the historical public
    # Connection webhook URL registered at /communications/v1/webhooks/{id}.
    app_v1.include_router(runtime_provider_webhook_router)
    app_v1.include_router(agent_webhook_ingress_router)

    if injector.get(Config).memory_runtime_service_key:
        # Hindsight's settings route (docs/features/agent-memory.md), served only while its
        # service key is set. An application of its own, so the product API's schema, docs,
        # authentication and metrics neither cover nor list it; like /metrics it is outside
        # /api, which keeps it off every ingress.
        memory_runtime = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        memory_runtime.include_router(memory_runtime_settings_router)
        attach_injector(memory_runtime, injector)
        app_v1.mount(MEMORY_RUNTIME_PREFIX, memory_runtime)

    http_registry = setup_http_metrics(subapi)

    @app_v1.get("/metrics")
    async def metrics(
        db: Annotated[PostgresRepositoryDelegate, Injected(PostgresRepositoryDelegate)],
        agent_service: Annotated[AgentService, Injected(AgentService)],
        communication_operations: Annotated[
            CommunicationOperationalRepository,
            Injected(CommunicationOperationalRepository),
        ],
        openrouter_keys: Annotated[OpenRouterKeyLookup, Injected(OpenRouterKeyLookup)],
    ):
        refresh_database_gauge(db.engine)
        refresh_agents_in_error(agent_service.count_agents_in_error)
        refresh_openrouter_credits(openrouter_keys.api_key)
        refresh_communication_metrics(communication_operations)
        return Response(
            content=render_metrics(REGISTRY, PROBE_REGISTRY, http_registry),
            media_type=CONTENT_TYPE_LATEST,
        )

    attach_injector(app_v1, injector)
    attach_injector(subapi, injector)

    origins = [
        "http://localhost",
        "http://localhost:3000",
        "http://127.0.0.1",
        "http://127.0.0.1:3000",
    ]

    app_v1.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["*"],
    )
    # Event streams are left alone by the middleware itself, and a response that sets its own
    # Content-Encoding (the artifact download) is too. Level 5 costs far less CPU than the
    # default 9 for nearly the same size.
    app_v1.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)

    return app_v1
