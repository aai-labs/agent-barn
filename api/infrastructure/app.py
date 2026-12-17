from injector import Module, provider, singleton

from api.core.config import Config, get_config
from api.domains.agent_memory.key_repository import MemoryKeyRepository
from api.domains.agents.event_handlers import (
    AgentBudgetEmailHandler,
    AgentFailureEmailHandler,
    AgentLifecycleEmailHandler,
    AgentVolumeEmailHandler,
)
from api.domains.agents.microsoft_graph_files import MicrosoftGraphFiles
from api.domains.agents.microsoft_graph_sites import MicrosoftGraphSites
from api.domains.agents.microsoft_identity import MicrosoftAppTokens, MicrosoftIdentityClient
from api.domains.agents.repository import AgentRepository
from api.domains.analytics.event_handlers import ProductAnalyticsHandler
from api.domains.anomalies.event_handlers import AnomalyAlertEmailHandler, AnomalyQuarantineHandler
from api.domains.artifacts.storage import ArtifactStorage
from api.domains.chat_grants.contract import ChatGrantVerifier
from api.domains.chat_grants.service import ChatGrantService
from api.domains.communications.plugins.agentbarn_telegram import AgentBarnTelegramPlatformPlugin
from api.domains.communications.plugins.discord import DiscordPlatformPlugin
from api.domains.communications.plugins.email import EmailPlatformPlugin
from api.domains.communications.plugins.registry import PlatformPluginRegistry
from api.domains.communications.plugins.slack import SlackPlatformPlugin
from api.domains.communications.plugins.teams import TeamsPlatformPlugin
from api.domains.communications.plugins.telegram import TelegramPlatformPlugin
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.plugins.whatsapp import WhatsAppPlatformPlugin
from api.domains.costs.repository import CostRepository
from api.domains.costs.sync import CostSynchronizer
from api.domains.environment_health.event_handlers import PlatformVolumeEmailHandler
from api.domains.events.constants import EVENT_DELIVERY_PROCESSING_STALE_SECONDS
from api.domains.events.handlers import EventHandlerRegistry
from api.domains.events.processor import EventDeliveryProcessor
from api.domains.events.reconciliation import EventDeliveryReconciler
from api.domains.events.repository import OutboxMessageRepository
from api.domains.events.security_audit import SecurityAuditProjection
from api.domains.events.transport import EventDeliveryTransport
from api.domains.llm_providers.lookup import OpenRouterKeyLookup
from api.domains.organizations.event_handlers import OrganizationBudgetEmailHandler, OrganizationTrialExpiryHandler
from api.domains.organizations.llm_budget_service import OrganizationLlmBudgetService
from api.domains.restore_points.garage_maintenance import RestorePointGarageMaintenance
from api.domains.restore_points.reconciliation import RestorePointReconciler
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.restore_points.service import RestorePointService
from api.domains.restore_points.transfer import RestorePointTransfers
from api.domains.subscriptions.plans import TierPlans
from api.domains.sync_provider.plugins.providers import shipped_plugins
from api.domains.sync_provider.plugins.registry import SyncProviderPluginRegistry
from api.domains.template_checks.keys import TemplateCheckKeys
from api.domains.tiers.trial_terms import FreeTierTrialTerms
from api.domains.tiers.usage_policy import TierUsagePolicy
from api.domains.usage.guard import UsageGuard
from api.domains.usage.plans import OrganizationPlans, TrialTermsEditor
from api.domains.workflows.approval_notices import ApprovalNoticeHandler
from api.domains.workflows.chat_news import WorkflowChatNewsHandler
from api.domains.workflows.controller import WorkflowControllerHandler
from api.infrastructure.clock import Clock
from api.infrastructure.communication_signals import CommunicationSignalBus
from api.infrastructure.email.client import EmailClient
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.litellm.client import LiteLLMClient
from api.infrastructure.openrouter.client import OpenRouterClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.s3.client import ArtifactStorage as S3ArtifactStorage


class AppModule(Module):
    @provider
    @singleton
    def provide_config(self) -> Config:
        return get_config()

    @provider
    @singleton
    def provide_postgres_delegate(self, config: Config) -> PostgresRepositoryDelegate:
        return PostgresRepositoryDelegate(config)

    @provider
    @singleton
    def provide_artifact_storage(self, storage: S3ArtifactStorage) -> ArtifactStorage:
        return storage

    @provider
    @singleton
    def provide_chat_grant_verifier(self, service: ChatGrantService) -> ChatGrantVerifier:
        return service

    @provider
    @singleton
    def provide_usage_guard(self, policy: TierUsagePolicy) -> UsageGuard:
        # What an Organization may start using is decided by its Tier.
        return policy

    @provider
    @singleton
    def provide_organization_plans(self, plans: TierPlans) -> OrganizationPlans:
        # A new Organization's plan and the trial's terms come from the Tier catalog.
        return plans

    @provider
    @singleton
    def provide_trial_terms_editor(self, terms: FreeTierTrialTerms) -> TrialTermsEditor:
        # The trial's terms are the Free Tier's, edited through the catalog.
        return terms

    @provider
    @singleton
    def provide_kubernetes_client(self, config: Config) -> KubernetesClient:
        return KubernetesClient(config)

    @provider
    @singleton
    def provide_communication_signal_bus(self, config: Config) -> CommunicationSignalBus:
        return CommunicationSignalBus(config)

    @provider
    @singleton
    def provide_platform_plugin_registry(
        self,
        config: Config,
        email_client: EmailClient,
    ) -> PlatformPluginRegistry:
        return PlatformPluginRegistry(
            [
                AgentBarnTelegramPlatformPlugin(config),
                DiscordPlatformPlugin(config),
                EmailPlatformPlugin(config, email_client),
                SlackPlatformPlugin(config),
                TeamsPlatformPlugin(config),
                TelegramPlatformPlugin(config),
                WebPlatformPlugin(),
                WhatsAppPlatformPlugin(),
            ]
        )

    @provider
    @singleton
    def provide_sync_provider_plugin_registry(
        self,
        config: Config,
        identity: MicrosoftIdentityClient,
        graph_sites: MicrosoftGraphSites,
        graph_files: MicrosoftGraphFiles,
        app_tokens: MicrosoftAppTokens,
    ) -> SyncProviderPluginRegistry:
        return SyncProviderPluginRegistry(shipped_plugins(config, identity, graph_sites, graph_files, app_tokens))

    @provider
    @singleton
    def provide_event_handler_registry(
        self,
        agent_lifecycle_email_handler: AgentLifecycleEmailHandler,
        agent_failure_email_handler: AgentFailureEmailHandler,
        organization_budget_email_handler: OrganizationBudgetEmailHandler,
        organization_trial_expiry_handler: OrganizationTrialExpiryHandler,
        agent_budget_email_handler: AgentBudgetEmailHandler,
        agent_volume_email_handler: AgentVolumeEmailHandler,
        platform_volume_email_handler: PlatformVolumeEmailHandler,
        anomaly_alert_email_handler: AnomalyAlertEmailHandler,
        anomaly_quarantine_handler: AnomalyQuarantineHandler,
        security_audit_projection: SecurityAuditProjection,
        product_analytics_handler: ProductAnalyticsHandler,
        workflow_controller_handler: WorkflowControllerHandler,
        workflow_chat_news_handler: WorkflowChatNewsHandler,
        approval_notice_handler: ApprovalNoticeHandler,
    ) -> EventHandlerRegistry:
        return EventHandlerRegistry(
            [
                agent_lifecycle_email_handler,
                agent_failure_email_handler,
                organization_budget_email_handler,
                organization_trial_expiry_handler,
                agent_budget_email_handler,
                agent_volume_email_handler,
                platform_volume_email_handler,
                anomaly_alert_email_handler,
                anomaly_quarantine_handler,
                security_audit_projection,
                product_analytics_handler,
                workflow_controller_handler,
                workflow_chat_news_handler,
                approval_notice_handler,
            ]
        )

    @provider
    @singleton
    def provide_event_delivery_transport(self, config: Config) -> EventDeliveryTransport:
        return EventDeliveryTransport(config)

    @provider
    def provide_event_delivery_reconciler(
        self,
        repository: OutboxMessageRepository,
        transport: EventDeliveryTransport,
    ) -> EventDeliveryReconciler:
        return EventDeliveryReconciler(repository=repository, transport=transport)

    @provider
    def provide_restore_point_reconciler(
        self,
        config: Config,
        repository: RestorePointRepository,
        service: RestorePointService,
        k8s: KubernetesClient,
        garage: RestorePointGarageMaintenance,
        transfers: RestorePointTransfers,
    ) -> RestorePointReconciler:
        return RestorePointReconciler(
            repository=repository,
            service=service,
            k8s=k8s,
            namespace=config.k8s_namespace,
            garage=garage,
            transfers=transfers,
        )

    @provider
    def provide_cost_synchronizer(
        self,
        config: Config,
        repository: CostRepository,
        agent_repository: AgentRepository,
        litellm: LiteLLMClient,
        openrouter: OpenRouterClient,
        memory_keys: MemoryKeyRepository,
        template_check_keys: TemplateCheckKeys,
        llm_budgets: OrganizationLlmBudgetService,
        openrouter_keys: OpenRouterKeyLookup,
    ) -> CostSynchronizer:
        return CostSynchronizer(
            repository=repository,
            agent_repository=agent_repository,
            spend_logs=litellm,
            generations=openrouter,
            encryption_key=config.agent_token_encryption_key,
            memory_key_hashes=config.memory_cost_key_hashes,
            memory_key_source=memory_keys.hashes,
            template_check_key_source=template_check_keys.organizations_by_key_hash,
            on_healed=llm_budgets.apply_healed_spend,
            openrouter_api_key=openrouter_keys.api_key,
        )

    @provider
    def provide_event_delivery_processor(
        self,
        repository: OutboxMessageRepository,
        handlers: EventHandlerRegistry,
    ) -> EventDeliveryProcessor:
        return EventDeliveryProcessor(
            repository=repository,
            handlers=handlers,
            processing_stale_seconds=EVENT_DELIVERY_PROCESSING_STALE_SECONDS,
        )

    @provider
    def provide_clock(self) -> Clock:
        return Clock.retrieve()
