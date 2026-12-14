from typing import cast

import pytest

from api.domains.agents.aai_cli_artifacts import (
    CONFIG_PATH,
    PROFILE_SLUGS,
    build_config_toml,
    build_env,
    build_integrations_policy_md,
    build_local_tools_policy_md,
    build_setup_sh,
    build_tool_context_md,
    env_var_for,
    store_providers_for,
)
from api.domains.agents.models import (
    ApolloContent,
    ConfluenceContent,
    FirecrawlContent,
    GmailContent,
    JiraContent,
    MerkysContent,
    PipedriveContent,
    SecretProvider,
    SharePointContent,
    validate_content,
)
from api.domains.integrations.plugins.providers import (
    ApolloPlugin,
    ConfluencePlugin,
    GmailPlugin,
    JiraPlugin,
    MerkysPlugin,
    PipedrivePlugin,
)

_GITHUB = validate_content(
    SecretProvider.GITHUB,
    {"token": "ghp_tok", "owner": "aai-labs", "repo": "agent-farm", "org": "aai-labs"},
)
_JIRA = validate_content(
    SecretProvider.JIRA,
    {
        "site_url": "https://x.atlassian.net",
        "email": "a@b.com",
        "api_token": "jira_tok",
    },
)
_CONFLUENCE = validate_content(
    SecretProvider.CONFLUENCE,
    {
        "site_url": "https://x.atlassian.net",
        "email": "a@b.com",
        "api_token": "conf_tok",
    },
)
_BITBUCKET = validate_content(
    SecretProvider.BITBUCKET,
    {
        "workspace": "my-workspace",
        "repo": "my-repo",
        "email": "a@b.com",
        "api_token": "bb_tok",
    },
)
_PIPEDRIVE = cast(
    PipedriveContent,
    validate_content(SecretProvider.PIPEDRIVE, {"api_token": "pd_tok"}),
)
_PIPEDRIVE_WITH_DOMAIN = cast(
    PipedriveContent,
    validate_content(SecretProvider.PIPEDRIVE, {"api_token": "pd_tok", "domain": "aai-labs"}),
)
_APOLLO = cast(ApolloContent, validate_content(SecretProvider.APOLLO, {"api_token": "apollo_key"}))
_MERKYS = cast(
    MerkysContent,
    validate_content(SecretProvider.MERKYS, {"base_url": "https://merkys.aai-labs.com", "api_key": "cb_merkys_key"}),
)

_SHAREPOINT = cast(
    SharePointContent,
    validate_content(
        SecretProvider.SHAREPOINT,
        {
            "connection_id": "33333333-3333-4333-8333-333333333333",
            "tenant_id": "22222222-2222-4222-8222-222222222222",
            "client_id": "11111111-1111-4111-8111-111111111111",
            "email": "someone@contoso.com",
            "scopes": ["Sites.Read.All"],
            "read_only": True,
            "refresh_token": "sp_refresh_tok",
            "sign_in_id": "44444444-4444-4444-8444-444444444444",
        },
    ),
)
_SHAREPOINT_READ_WRITE = _SHAREPOINT.model_copy(update={"read_only": False, "scopes": ["Sites.ReadWrite.All"]})

_SELECTED_SITES = cast(
    SharePointContent,
    validate_content(
        SecretProvider.SHAREPOINT,
        {
            "mode": "selected_sites",
            "connection_id": "33333333-3333-4333-8333-333333333333",
            "tenant_id": "22222222-2222-4222-8222-222222222222",
            "client_id": "11111111-1111-4111-8111-111111111111",
            "email": "admin@contoso.com",
            "scopes": ["Sites.Selected"],
            "sites": [
                {"url": "https://contoso.sharepoint.com/sites/finance", "site_id": "s1", "permission_id": "p1"},
                {"url": "https://contoso.sharepoint.com/sites/legal", "site_id": "s2", "permission_id": "p2"},
            ],
        },
    ),
)
_TOKEN_URL = "http://agentbarn-api:8001/ingest/v1/agents/a1/integrations/sharepoint/token"


# The existing gateway-routed aai-cli plugins use EgressMode.GATEWAY_PROXY (see
# providers.py); SharePoint preserves staging's direct delegated-token profile.
# aai_cli_profile_block still exists as the seam a future non-gateway provider would
# use, and is exercised directly here rather than through build_config_toml.


def test_jira_direct_profile_scoped_token_uses_atlassian_cloud_gateway_url():
    jira_scoped = validate_content(
        SecretProvider.JIRA,
        {
            "site_url": "https://x.atlassian.net",
            "email": "svc-account@x.com",
            "api_token": "jira_scoped_tok",
            "use_scoped_token": True,
            "cloud_id": "cloud-abc",
        },
    )
    block = JiraPlugin().aai_cli_profile_block(cast(JiraContent, jira_scoped))
    assert "[profiles.jira-work]" in block
    assert 'auth_type = "basic_api_token"' in block
    assert 'site_url = "https://api.atlassian.com/ex/jira/cloud-abc"' in block
    assert 'email = "svc-account@x.com"' in block


def test_config_toml_gateway_github_uses_existing_aai_cli_contract():
    toml = build_config_toml(
        {SecretProvider.GITHUB: _GITHUB},
        gateway_base_url="http://credential-gateway:8003/gateway/v1",
    )

    assert 'auth_type = "bearer_token"' in toml
    assert 'base_url = "http://credential-gateway:8003/gateway/v1/p/github"' in toml
    assert 'token_env = "AF_GATEWAY_TOKEN_GITHUB"' in toml
    assert 'token_secret = "github.token"' not in toml
    assert "ghp_tok" not in toml


@pytest.mark.parametrize(
    ("provider", "content", "endpoint_field"),
    [
        (SecretProvider.JIRA, _JIRA, "site_url"),
        (SecretProvider.CONFLUENCE, _CONFLUENCE, "site_url"),
        (SecretProvider.BITBUCKET, _BITBUCKET, "base_url"),
        (SecretProvider.PIPEDRIVE, _PIPEDRIVE, "base_url"),
        (SecretProvider.MERKYS, _MERKYS, "base_url"),
    ],
)
def test_config_toml_gateway_http_provider_uses_existing_bearer_contract(provider, content, endpoint_field):
    toml = build_config_toml(
        {provider: content},
        gateway_base_url="http://credential-gateway:8003/gateway/v1",
    )

    assert 'auth_type = "bearer_token"' in toml
    assert f'{endpoint_field} = "http://credential-gateway:8003/gateway/v1/p/{provider.value}"' in toml
    assert f'token_env = "AF_GATEWAY_TOKEN_{provider.value.upper()}"' in toml
    assert "_secret =" not in toml


def test_store_excludes_every_gateway_aai_cli_provider():
    decrypted = {
        SecretProvider.GITHUB: _GITHUB,
        SecretProvider.JIRA: _JIRA,
        SecretProvider.CONFLUENCE: _CONFLUENCE,
        SecretProvider.BITBUCKET: _BITBUCKET,
        SecretProvider.PIPEDRIVE: _PIPEDRIVE,
        SecretProvider.MERKYS: _MERKYS,
    }

    assert store_providers_for(decrypted) == {}


def test_jira_direct_profile_scoped_token_missing_cloud_id_skips_profile():
    jira_scoped_no_cloud_id = validate_content(
        SecretProvider.JIRA,
        {
            "site_url": "https://x.atlassian.net",
            "email": "svc-account@x.com",
            "api_token": "jira_scoped_tok",
            "use_scoped_token": True,
        },
    )
    block = JiraPlugin().aai_cli_profile_block(cast(JiraContent, jira_scoped_no_cloud_id))
    assert "[profiles.jira-work]" not in block
    assert "cloud_id missing" in block


def test_confluence_direct_profile_scoped_token_uses_atlassian_cloud_gateway_url():
    confluence_scoped = validate_content(
        SecretProvider.CONFLUENCE,
        {
            "site_url": "https://x.atlassian.net",
            "email": "svc-account@x.com",
            "api_token": "conf_scoped_tok",
            "use_scoped_token": True,
            "cloud_id": "cloud-abc",
        },
    )
    block = ConfluencePlugin().aai_cli_profile_block(cast(ConfluenceContent, confluence_scoped))
    assert "[profiles.confluence-work]" in block
    assert 'auth_type = "basic_api_token"' in block
    assert 'site_url = "https://api.atlassian.com/ex/confluence/cloud-abc"' in block
    assert 'email = "svc-account@x.com"' in block


def test_pipedrive_direct_profile_without_domain_omits_base_url():
    block = PipedrivePlugin().aai_cli_profile_block(_PIPEDRIVE)
    assert "[profiles.pipedrive-work]" in block
    assert 'auth_type = "pipedrive_personal_token"' in block
    assert 'api_token_secret = "pipedrive.api_token"' in block
    assert "base_url" not in block
    assert "pd_tok" not in block


def test_pipedrive_direct_profile_with_domain_emits_base_url():
    block = PipedrivePlugin().aai_cli_profile_block(_PIPEDRIVE_WITH_DOMAIN)
    assert "[profiles.pipedrive-work]" in block
    assert 'base_url = "https://aai-labs.pipedrive.com"' in block


def test_apollo_direct_profile_uses_api_key():
    toml = ApolloPlugin().aai_cli_profile_block(_APOLLO)
    assert "[profiles.apollo-work]" in toml
    assert 'provider = "apollo"' in toml
    assert 'auth_type = "apollo_api_key"' in toml
    assert 'api_token_secret = "apollo.api_token"' in toml
    # aai-cli's default is Apollo's public API; nothing may redirect the key elsewhere.
    assert "base_url" not in toml
    assert "apollo_key" not in toml


def test_merkys_direct_profile_sends_the_key_in_a_header_to_the_saved_url():
    toml = MerkysPlugin().aai_cli_profile_block(_MERKYS)
    assert "[profiles.merkys-work]" in toml
    assert 'provider = "merkys"' in toml
    assert 'auth_type = "api_key_header"' in toml
    assert 'base_url = "https://merkys.aai-labs.com"' in toml
    assert 'api_token_secret = "merkys.api_key"' in toml
    assert "cb_merkys_key" not in toml


def test_merkys_direct_profile_is_valid_aai_cli_config():
    import tomllib

    profile = tomllib.loads(MerkysPlugin().aai_cli_profile_block(_MERKYS))["profiles"]["merkys-work"]
    assert profile == {
        "provider": "merkys",
        "auth_type": "api_key_header",
        "base_url": "https://merkys.aai-labs.com",
        "api_token_secret": "merkys.api_key",
    }


_GMAIL = cast(
    GmailContent,
    validate_content(
        SecretProvider.GMAIL,
        {
            "email": "alice@example.com",
            "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
            "refresh_token": "gmail_rt",
            "client_id": "client.apps.googleusercontent.com",
            "client_secret": "gmail_cs",
        },
    ),
)


def test_gmail_profile_refreshes_through_the_secret_store():
    toml = GmailPlugin().aai_cli_profile_block(_GMAIL)
    assert "[profiles.gmail-work]" in toml
    assert 'provider = "google"' in toml
    assert 'auth_type = "bearer_token"' in toml
    assert 'client_id = "client.apps.googleusercontent.com"' in toml
    assert 'client_secret_secret = "google.gmail_client_secret"' in toml
    assert 'refresh_token_secret = "google.gmail_refresh_token"' in toml
    assert 'user_id = "me"' in toml
    # Only references go in the mounted config; the values ride in the pod Secret.
    assert "gmail_rt" not in toml
    assert "gmail_cs" not in toml


def test_setup_sh_gmail_stores_client_secret_and_refresh_token():
    setup = build_setup_sh([SecretProvider.GMAIL])
    assert (
        f"printf '%s' \"$AAI_SECRET_GOOGLE_GMAIL_CLIENT_SECRET\" | "
        f"aai-cli --config {CONFIG_PATH} secrets set google.gmail_client_secret" in setup
    )
    assert (
        f"printf '%s' \"$AAI_SECRET_GOOGLE_GMAIL_REFRESH_TOKEN\" | "
        f"aai-cli --config {CONFIG_PATH} secrets set google.gmail_refresh_token" in setup
    )


def test_build_env_gmail_emits_client_secret_and_refresh_token():
    assert build_env({SecretProvider.GMAIL: _GMAIL}) == {
        "AAI_SECRET_GOOGLE_GMAIL_CLIENT_SECRET": "gmail_cs",
        "AAI_SECRET_GOOGLE_GMAIL_REFRESH_TOKEN": "gmail_rt",
    }


def test_gmail_context_and_policy_name_the_account_and_read_only_access():
    context = build_tool_context_md({SecretProvider.GMAIL: _GMAIL})
    assert "- **Gmail** (`gmail-work`): signed in as alice@example.com (read-only)" in context
    policy = build_integrations_policy_md({SecretProvider.GMAIL: _GMAIL})
    assert "- **Gmail**: `--profile gmail-work`" in policy
    assert "read-only" in policy
    assert "aai-gmail" in policy
    assert "gmail_rt" not in context + policy


def test_setup_sh_cp_always_and_secrets_set_per_store_provider():
    setup = build_setup_sh([SecretProvider.JIRA, SecretProvider.GITHUB])
    assert f"cp /app/config/aai-cli-config.toml {CONFIG_PATH}" in setup
    assert (
        f"printf '%s' \"$AAI_SECRET_JIRA_API_TOKEN\" | "
        f"aai-cli --config {CONFIG_PATH} secrets set jira.api_token" in setup
    )
    assert "secrets set github.token" in setup
    assert "jira_tok" not in setup


def test_setup_sh_pipedrive_sets_secret():
    setup = build_setup_sh([SecretProvider.PIPEDRIVE])
    assert (
        f"printf '%s' \"$AAI_SECRET_PIPEDRIVE_API_TOKEN\" | "
        f"aai-cli --config {CONFIG_PATH} secrets set pipedrive.api_token" in setup
    )


def test_setup_sh_merkys_sets_secret():
    setup = build_setup_sh([SecretProvider.MERKYS])
    assert (
        f"printf '%s' \"$AAI_SECRET_MERKYS_API_KEY\" | "
        f"aai-cli --config {CONFIG_PATH} secrets set merkys.api_key" in setup
    )


def test_build_env_carries_the_merkys_key_for_the_store():
    from api.domains.agents.aai_cli_artifacts import build_env

    assert build_env({SecretProvider.MERKYS: _MERKYS}) == {"AAI_SECRET_MERKYS_API_KEY": "cb_merkys_key"}


def test_setup_sh_apollo_sets_secret():
    setup = build_setup_sh([SecretProvider.APOLLO])
    assert (
        f"printf '%s' \"$AAI_SECRET_APOLLO_API_TOKEN\" | "
        f"aai-cli --config {CONFIG_PATH} secrets set apollo.api_token" in setup
    )


def test_setup_sh_no_store_providers_only_copies():
    setup = build_setup_sh([])
    assert f"cp /app/config/aai-cli-config.toml {CONFIG_PATH}" in setup
    assert "secrets set" not in setup


def test_build_env_maps_tokens_to_env_vars():
    env = build_env({SecretProvider.JIRA: _JIRA, SecretProvider.GITHUB: _GITHUB})
    assert env == {
        "AAI_SECRET_JIRA_API_TOKEN": "jira_tok",
        "AAI_SECRET_GITHUB_TOKEN": "ghp_tok",
    }


def test_build_env_pipedrive_emits_secret():
    env = build_env({SecretProvider.PIPEDRIVE: _PIPEDRIVE})
    assert env == {"AAI_SECRET_PIPEDRIVE_API_TOKEN": "pd_tok"}


def test_build_env_ignores_providers_that_do_not_use_the_secret_store():
    # Firecrawl is platform infrastructure injected as plain env, so a mixed provider
    # map can be passed to build_env safely.
    firecrawl = validate_content(SecretProvider.FIRECRAWL, {"api_key": "fc_key"})
    assert build_env({SecretProvider.FIRECRAWL: firecrawl}) == {}


def test_config_toml_hermes_home_dir_uses_opt_data_paths():
    toml = build_config_toml({SecretProvider.JIRA: _JIRA}, home_dir="/opt/data")
    assert 'secrets_file = "/opt/data/.config/aai-cli/aai-secrets.enc.json"' in toml
    assert 'key_file = "/opt/data/.config/aai-cli/key"' in toml
    assert "/home/node" not in toml


def test_config_toml_default_home_dir_is_home_node():
    toml = build_config_toml({SecretProvider.JIRA: _JIRA})
    assert "/home/node/.config/aai-cli" in toml


def test_setup_sh_hermes_home_dir_exports_opt_data():
    setup = build_setup_sh([SecretProvider.JIRA], home_dir="/opt/data")
    assert "export HOME=/opt/data" in setup
    assert "mkdir -p /opt/data/.config/aai-cli" in setup
    assert "cp /app/config/aai-cli-config.toml /opt/data/.config/aai-cli/config.toml" in setup
    assert "/home/node" not in setup


def test_setup_sh_default_home_dir_is_home_node():
    setup = build_setup_sh([])
    assert "export HOME=/home/node" in setup


# --- build_tool_context_md ----------------------------------------------------


def test_tool_context_md_empty_when_no_secrets():
    assert build_tool_context_md({}) == ""


def test_tool_context_md_lists_github_profile():
    md = build_tool_context_md({SecretProvider.GITHUB: _GITHUB})
    assert "github-work" in md
    assert "aai-labs/agent-farm" in md
    assert "Do not ask the user to re-provide" in md


def test_tool_context_md_lists_jira_profile():
    md = build_tool_context_md({SecretProvider.JIRA: _JIRA})
    assert "jira-work" in md
    assert "https://x.atlassian.net" in md
    assert "a@b.com" in md


def test_tool_context_md_lists_confluence_profile():
    md = build_tool_context_md({SecretProvider.CONFLUENCE: _CONFLUENCE})
    assert "confluence-work" in md
    assert "https://x.atlassian.net" in md


def test_tool_context_md_lists_bitbucket_profile():
    md = build_tool_context_md({SecretProvider.BITBUCKET: _BITBUCKET})
    assert "bitbucket-work" in md
    assert "my-workspace/my-repo" in md


def test_tool_context_md_empty_when_only_firecrawl():
    # Firecrawl has no aai-cli profile, so it is not an "integration" in this sense.
    md = build_tool_context_md({SecretProvider.FIRECRAWL: FirecrawlContent(api_key="fc-x")})
    assert md == ""


def test_tool_context_md_lists_pipedrive():
    md = build_tool_context_md({SecretProvider.PIPEDRIVE: _PIPEDRIVE})
    assert "- **Pipedrive** (`pipedrive-work`)" in md


def test_tool_context_md_lists_apollo():
    md = build_tool_context_md({SecretProvider.APOLLO: _APOLLO})
    assert "- **Apollo** (`apollo-work`)" in md


def test_tool_context_md_lists_merkys_with_its_url():
    md = build_tool_context_md({SecretProvider.MERKYS: _MERKYS})
    assert "- **Merkys** (`merkys-work`): https://merkys.aai-labs.com" in md
    assert "cb_merkys_key" not in md


def test_tool_context_md_never_leaks_tokens():
    md = build_tool_context_md(
        {
            SecretProvider.GITHUB: _GITHUB,
            SecretProvider.JIRA: _JIRA,
            SecretProvider.BITBUCKET: _BITBUCKET,
        }
    )
    assert "ghp_tok" not in md
    assert "jira_tok" not in md
    assert "bb_tok" not in md


def test_tool_context_md_lists_multiple_providers():
    md = build_tool_context_md(
        {
            SecretProvider.GITHUB: _GITHUB,
            SecretProvider.JIRA: _JIRA,
            SecretProvider.CONFLUENCE: _CONFLUENCE,
        }
    )
    assert "github-work" in md
    assert "jira-work" in md
    assert "confluence-work" in md


# --- build_integrations_policy_md ---------------------------------------------


def test_integrations_policy_md_empty_when_no_secrets():
    assert build_integrations_policy_md({}) == ""


def test_integrations_policy_md_empty_when_no_provider_has_a_profile():
    """Providers reached by other means (gog, Firecrawl) must not produce a bare header.

    The block opens with "aai-cli is the only way to reach them — always pass --profile",
    which contradicts those tools' own guidance when no aai-cli profile follows it.
    """
    decrypted = {
        SecretProvider.GOOGLE_WORKSPACE: validate_content(
            SecretProvider.GOOGLE_WORKSPACE,
            {
                "email": "user@example.com",
                "services": ["gmail"],
                "refresh_token": "rt-123",
            },
        ),
        SecretProvider.FIRECRAWL: FirecrawlContent(api_key="fc-x"),
    }
    assert build_integrations_policy_md(decrypted) == ""


def test_integrations_policy_md_includes_no_fallback_policy():
    md = build_integrations_policy_md({SecretProvider.JIRA: _JIRA})
    # aai-cli is the only path; always pass --profile; no browser/curl/HTTP fallback;
    # don't invent URLs/tokens; pointer to the on-demand skill docs.
    assert "aai-cli" in md
    assert "--profile" in md
    assert "curl" in md
    assert "./skills/aai-<integration>/SKILL.md" in md


def test_integrations_policy_md_notes_the_gateway_after_the_capability():
    md = build_integrations_policy_md({SecretProvider.JIRA: _JIRA}, frozenset({SecretProvider.JIRA}))
    assert (
        "- **Jira**: `--profile jira-work` — issues (comments, attachments), sprints, boards, projects, users; "
        "reached through Agent Barn, which holds its credential, so this machine has none\n"
    ) in md


def test_integrations_policy_md_leaves_direct_integrations_without_a_gateway_note():
    md = build_integrations_policy_md({SecretProvider.JIRA: _JIRA})
    assert "Agent Barn" not in md.split("If an aai-cli command fails")[0]


def test_integrations_policy_md_says_what_a_refused_credential_means():
    md = build_integrations_policy_md({SecretProvider.JIRA: _JIRA})
    assert "fails with `auth_error` or reports HTTP 401 or 403" in md
    assert "Do not retry it, look for another route, or ask for a credential in chat." in md
    assert 'share the Integrations settings link from "Working with people"' in md
    assert md.rstrip().endswith("check the connection and its access.")


def test_integrations_policy_md_tells_throttling_apart_from_a_refused_credential():
    md = build_integrations_policy_md({SecretProvider.JIRA: _JIRA})
    assert "fails with `rate_limited`, or its error details mention a rate" in md
    assert "don't ask anyone to reconnect it" in md
    assert md.index("rate_limited") < md.index("`auth_error` or reports HTTP 401 or 403")


def test_integrations_policy_md_avoids_text_the_hermes_context_scanner_blocks():
    md = build_integrations_policy_md({SecretProvider.JIRA: _JIRA}, frozenset({SecretProvider.JIRA}))
    for forbidden in ("curl ", "AF_GATEWAY", "Authorization", "Bearer", "$"):
        assert forbidden not in md


def test_integrations_policy_md_includes_nested_command_grammar():
    # Agents burn turns guessing subcommands (they try `... get AF-147` at the top
    # level); the block must show the 3-level grammar, a worked example, and steer
    # them to read the skill file rather than look it up by name.
    md = build_integrations_policy_md({SecretProvider.JIRA: _JIRA})
    assert "aai-cli --profile <slug> <service> <resource> <verb>" in md
    assert "aai-cli --profile jira-work jira issues get AF-147" in md
    assert "./skills/aai-<integration>/SKILL.md" in md


def test_integrations_policy_md_emits_profile_line_per_provider():
    md = build_integrations_policy_md({SecretProvider.JIRA: _JIRA})
    assert "--profile jira-work" in md


def test_integrations_policy_md_appends_capability_to_repo_scoped_line():
    # The GitHub/Bitbucket lines are built by a different branch than the rest; the
    # capability has to survive that path too, without losing the repo mapping.
    github = validate_content(
        SecretProvider.GITHUB,
        {"token": "ghp_tok", "owner": "acme", "org": "acme", "repos": ["web"]},
    )
    md = build_integrations_policy_md({SecretProvider.GITHUB: github})
    assert "`--profile github-work` → acme/web" in md
    assert "Actions runs" in md


def test_integrations_policy_md_github_multi_repo_lists_all_profiles():
    github = validate_content(
        SecretProvider.GITHUB,
        {
            "token": "ghp_tok",
            "owner": "aai-labs",
            "repos": ["agent-farm", "ocbw"],
            "org": "aai-labs",
        },
    )
    md = build_integrations_policy_md({SecretProvider.GITHUB: github})
    assert "--profile github-work" in md
    assert "--profile github-work-2" in md


def test_integrations_policy_md_github_multi_repo_maps_each_slug_to_its_repo():
    # An agent with several repos can't act on a bare slug list — each --profile
    # must name the owner/repo it targets so the agent picks the right one.
    github = validate_content(
        SecretProvider.GITHUB,
        {
            "token": "ghp_tok",
            "owner": "aai-labs",
            "repos": ["agent-farm", "ocbw"],
            "org": "aai-labs",
        },
    )
    md = build_integrations_policy_md({SecretProvider.GITHUB: github})
    assert "`--profile github-work` → aai-labs/agent-farm" in md
    assert "`--profile github-work-2` → aai-labs/ocbw" in md


def test_integrations_policy_md_github_no_repo_guides_repo_flag():
    # No repo is baked into the profile, so the profile has no `repo =` line and
    # aai-cli requires `--repo`; the block must tell the agent to pass it.
    # A non-aai-labs owner, asserted verbatim: the owner is taken from the configured
    # secret (content.owner), never hardcoded, so this works for any org.
    github = validate_content(
        SecretProvider.GITHUB,
        {"token": "ghp_tok", "owner": "octo-org", "org": "octo-org"},
    )
    md = build_integrations_policy_md({SecretProvider.GITHUB: github})
    assert "--profile github-work" in md
    assert "owner `octo-org`" in md
    assert "aai-labs" not in md
    assert "no repo configured" in md
    assert "--repo" in md


def test_integrations_policy_md_bitbucket_multi_repo_maps_each_slug_to_its_repo():
    # Same guarantee as GitHub, for Bitbucket's workspace/repo scoping.
    bitbucket = validate_content(
        SecretProvider.BITBUCKET,
        {
            "workspace": "my-workspace",
            "repos": ["repo-a", "repo-b"],
            "email": "a@b.com",
            "api_token": "bb_tok",
        },
    )
    md = build_integrations_policy_md({SecretProvider.BITBUCKET: bitbucket})
    assert "`--profile bitbucket-work` → my-workspace/repo-a" in md
    assert "`--profile bitbucket-work-2` → my-workspace/repo-b" in md


def test_integrations_policy_md_bitbucket_no_repo_guides_repo_flag():
    bitbucket = validate_content(
        SecretProvider.BITBUCKET,
        {"workspace": "my-workspace", "email": "a@b.com", "api_token": "bb_tok"},
    )
    md = build_integrations_policy_md({SecretProvider.BITBUCKET: bitbucket})
    assert "--profile bitbucket-work" in md
    assert "no repo configured" in md
    assert "--repo" in md


def test_integrations_policy_md_pipedrive_emits_profile_line():
    md = build_integrations_policy_md({SecretProvider.PIPEDRIVE: _PIPEDRIVE})
    assert "--profile pipedrive-work" in md
    assert "pd_tok" not in md


def test_integrations_policy_md_apollo_names_profile_and_access_limits():
    md = build_integrations_policy_md({SecretProvider.APOLLO: _APOLLO})
    assert "- **Apollo**: `--profile apollo-work` — people and organization search" in md
    # A key limited to some endpoints, or a Free plan, gets 403 on others; the agent must
    # not read that as an outage.
    assert "endpoints chosen when it was created" in md
    assert "paid Apollo plan" in md
    assert "apollo_key" not in md


def test_integrations_policy_md_merkys_names_profile_and_whose_access_it_has():
    md = build_integrations_policy_md({SecretProvider.MERKYS: _MERKYS})
    assert "- **Merkys**: `--profile merkys-work` — ask questions" in md
    # The agent must not read an empty list or a 403 as "no such data" or "Merkys is down".
    assert "API key's owner" in md
    assert "cb_merkys_key" not in md


def test_profile_slugs_are_single_source_of_truth_for_jira():
    # The config.toml profile header and the agents_md --profile line must both derive
    # from PROFILE_SLUGS, so they can never drift apart.
    slug = PROFILE_SLUGS[SecretProvider.JIRA]
    assert f"[profiles.{slug}]" in build_config_toml({SecretProvider.JIRA: _JIRA})
    assert f"--profile {slug}" in build_integrations_policy_md({SecretProvider.JIRA: _JIRA})


def test_local_tools_block_names_credential_free_capabilities():
    """A tool with no provider can never reach the integrations block, which is built from
    configured secrets — so without this the agent never learns Excel exists."""
    md = build_local_tools_policy_md(["Jira", "Excel"])
    assert "aai-cli excel" in md
    assert ".csv" in md
    # The integrations block tells the agent to always pass --profile; this must say the
    # opposite, or it will invent one.
    assert "no `--profile`" in md
    assert "./skills/aai-excel/SKILL.md" in md


def test_local_tools_block_is_empty_when_the_skill_is_not_mounted():
    """It is opt-in: advertising a skill the agent has not been given would send it after
    a file reference that was never mounted."""
    assert build_local_tools_policy_md(["GitHub", "Jira"]) == ""
    assert build_local_tools_policy_md([]) == ""


def test_local_tools_block_leaves_file_location_and_attaching_to_the_delivery_block():
    """Where to write a shared file and how to attach it depend on the agent's Connections,
    not on which tool produced it, so both live in the file-delivery block only."""
    md = build_local_tools_policy_md(["Excel"])
    assert "MEDIA:" not in md
    assert "/workspace" not in md


def test_local_tools_block_forbids_the_python_fallback():
    """Describing the tool was not enough — agents reached for openpyxl anyway and
    hand-rolled a zip. The integrations block works because it names the wrong path and
    forbids it; do the same here."""
    md = build_local_tools_policy_md(["Excel"])
    assert "openpyxl" in md
    assert "Do not write Python" in md
    assert "only supported way" in md


def test_env_var_for():
    assert env_var_for("jira.api_token") == "AAI_SECRET_JIRA_API_TOKEN"
    assert env_var_for("github.token") == "AAI_SECRET_GITHUB_TOKEN"
    assert env_var_for("pipedrive.api_token") == "AAI_SECRET_PIPEDRIVE_API_TOKEN"


def test_config_toml_emits_only_present_store_profiles():
    toml = build_config_toml(
        {
            SecretProvider.JIRA: _JIRA,
            SecretProvider.CONFLUENCE: _CONFLUENCE,
            SecretProvider.GITHUB: _GITHUB,
        },
        gateway_base_url="http://credential-gateway:8003/gateway/v1",
    )
    assert 'secrets_file = "/home/node/.config/aai-cli/aai-secrets.enc.json"' in toml
    assert 'key_file = "/home/node/.config/aai-cli/key"' in toml
    assert "[profiles.jira-work]" in toml
    assert "[profiles.confluence-work]" in toml
    assert "[profiles.github-work]" in toml
    assert "[profiles.bitbucket-work]" not in toml
    assert "[profiles.pipedrive-work]" not in toml
    assert 'token_env = "AF_GATEWAY_TOKEN_JIRA"' in toml
    assert 'token_env = "AF_GATEWAY_TOKEN_GITHUB"' in toml
    assert 'site_url = "http://credential-gateway:8003/gateway/v1/p/jira"' in toml
    assert 'owner = "aai-labs"' in toml
    # token values never appear in the config
    assert "jira_tok" not in toml
    assert "ghp_tok" not in toml


def test_tool_context_md_lists_providers_without_metadata():
    # Providers with no per-secret metadata worth printing (no site URL, no
    # owner/workspace) are still listed. The block's job is "credentials are already in
    # place", and that matters most for exactly these: such an agent used to get no
    # block at all and would tell the user it had no access.
    md = build_tool_context_md({SecretProvider.PIPEDRIVE: _PIPEDRIVE})
    assert "- **Pipedrive** (`pipedrive-work`)" in md


def test_integrations_policy_md_never_leaks_tokens():
    md = build_integrations_policy_md(
        {
            SecretProvider.GITHUB: _GITHUB,
            SecretProvider.JIRA: _JIRA,
            SecretProvider.PIPEDRIVE: _PIPEDRIVE,
        }
    )
    assert "ghp_tok" not in md
    assert "jira_tok" not in md
    assert "pd_tok" not in md


def test_config_toml_sharepoint_uses_aai_clis_delegated_microsoft_profile():
    toml = build_config_toml({SecretProvider.SHAREPOINT: _SHAREPOINT})
    assert "[profiles.sharepoint-work]" in toml
    assert 'provider = "microsoft"' in toml
    assert 'auth_type = "microsoft_delegated"' in toml
    assert 'tenant_id = "22222222-2222-4222-8222-222222222222"' in toml
    assert 'client_id = "11111111-1111-4111-8111-111111111111"' in toml
    assert 'scope = "https://graph.microsoft.com/Sites.Read.All offline_access"' in toml
    assert 'refresh_token_secret = "microsoft.sharepoint_refresh_token"' in toml
    # the token itself goes through the secret store, never the config
    assert "sp_refresh_tok" not in toml


def test_config_toml_sharepoint_read_write_scope():
    toml = build_config_toml({SecretProvider.SHAREPOINT: _SHAREPOINT_READ_WRITE})
    assert 'scope = "https://graph.microsoft.com/Sites.ReadWrite.All offline_access"' in toml


def test_build_env_carries_the_sharepoint_refresh_token_and_sign_in_marker():
    env = build_env({SecretProvider.SHAREPOINT: _SHAREPOINT})
    assert env["AAI_SECRET_MICROSOFT_SHAREPOINT_REFRESH_TOKEN"] == "sp_refresh_tok"
    assert env["AAI_SHAREPOINT_SIGN_IN_ID"] == "44444444-4444-4444-8444-444444444444"


def test_setup_sh_writes_the_sharepoint_token_only_for_a_new_sign_in():
    # aai-cli rotates the refresh token in its store; rewriting the original on every boot
    # would throw the rotation away and end access 90 days after sign-in.
    script = build_setup_sh([SecretProvider.SHAREPOINT])
    marker = "/home/node/.config/aai-cli/microsoft.sharepoint_refresh_token.sign-in"
    assert f'if [ "$(cat {marker} 2>/dev/null)" != "$AAI_SHAREPOINT_SIGN_IN_ID" ]; then' in script
    assert (
        "printf '%s' \"$AAI_SECRET_MICROSOFT_SHAREPOINT_REFRESH_TOKEN\" | aai-cli --config "
        "/home/node/.config/aai-cli/config.toml secrets set microsoft.sharepoint_refresh_token"
    ) in script
    assert f"printf '%s' \"$AAI_SHAREPOINT_SIGN_IN_ID\" > {marker}" in script
    assert script.rstrip().endswith("fi")


def test_setup_sh_new_sign_in_check_actually_gates_the_write(tmp_path):
    import subprocess

    store = tmp_path / "store"
    calls = tmp_path / "calls"
    fake_cli = tmp_path / "aai-cli"
    fake_cli.write_text(f'#!/bin/sh\necho "$@" >> {calls}\ncat > /dev/null\n')
    fake_cli.chmod(0o755)
    script = build_setup_sh([SecretProvider.SHAREPOINT], home_dir=str(tmp_path / "home"), store_dir=str(store)).replace(
        "cp /app/config/aai-cli-config.toml", "true"
    )
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "AAI_SECRET_MICROSOFT_SHAREPOINT_REFRESH_TOKEN": "rt",
        "AAI_SHAREPOINT_SIGN_IN_ID": "sign-in-1",
    }

    def boot(sign_in_id: str) -> int:
        subprocess.run(["sh", "-c", script], env={**env, "AAI_SHAREPOINT_SIGN_IN_ID": sign_in_id}, check=True)
        return calls.read_text().count("microsoft.sharepoint_refresh_token") if calls.exists() else 0

    assert boot("sign-in-1") == 1  # first boot writes it
    assert boot("sign-in-1") == 1  # a restart keeps aai-cli's rotated token
    assert boot("sign-in-2") == 2  # a reconnect replaces it


def test_setup_sh_removes_a_left_over_sharepoint_token_when_sharepoint_is_gone():
    script = build_setup_sh([SecretProvider.GITHUB])
    marker = "/home/node/.config/aai-cli/microsoft.sharepoint_refresh_token.sign-in"
    assert f"if [ -f {marker} ]; then" in script
    assert (
        "aai-cli --secrets-file /home/node/.config/aai-cli/aai-secrets.enc.json "
        "--key-file /home/node/.config/aai-cli/key secrets remove microsoft.sharepoint_refresh_token || true"
    ) in script
    assert f"rm -f {marker}" in script


def test_setup_sh_without_profiles_skips_the_config_but_still_cleans_up():
    script = build_setup_sh([], install_config=False)
    assert "cp /app/config/aai-cli-config.toml" not in script
    assert "secrets remove microsoft.sharepoint_refresh_token" in script


def test_setup_sh_cleanup_actually_removes_the_token_after_sharepoint_is_removed(tmp_path):
    import subprocess

    store = tmp_path / "store"
    calls = tmp_path / "calls"
    fake_cli = tmp_path / "aai-cli"
    fake_cli.write_text(f'#!/bin/sh\necho "$@" >> {calls}\ncat > /dev/null\n')
    fake_cli.chmod(0o755)
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "AAI_SECRET_MICROSOFT_SHAREPOINT_REFRESH_TOKEN": "rt",
        "AAI_SHAREPOINT_SIGN_IN_ID": "sign-in-1",
    }
    home = str(tmp_path / "home")

    def boot(providers: list[SecretProvider]) -> None:
        script = build_setup_sh(providers, home_dir=home, store_dir=str(store), install_config=False)
        subprocess.run(["sh", "-c", script], env=env, check=True, stdin=subprocess.DEVNULL)

    boot([SecretProvider.SHAREPOINT])
    marker = store / "microsoft.sharepoint_refresh_token.sign-in"
    assert marker.exists()

    boot([])  # SharePoint was removed from the agent

    assert "secrets remove microsoft.sharepoint_refresh_token" in calls.read_text()
    assert not marker.exists()
    boot([])  # and nothing more to do on the next boot
    assert calls.read_text().count("secrets remove") == 1


def test_store_dir_moves_the_secret_store_but_not_the_config():
    toml = build_config_toml({SecretProvider.JIRA: _JIRA}, store_dir="/home/node/.openclaw/aai-cli")
    assert 'secrets_file = "/home/node/.openclaw/aai-cli/aai-secrets.enc.json"' in toml
    assert 'key_file = "/home/node/.openclaw/aai-cli/key"' in toml
    setup = build_setup_sh([SecretProvider.JIRA], store_dir="/home/node/.openclaw/aai-cli")
    assert "mkdir -p /home/node/.config/aai-cli /home/node/.openclaw/aai-cli" in setup
    assert "cp /app/config/aai-cli-config.toml /home/node/.config/aai-cli/config.toml" in setup


def test_tool_context_md_says_sharepoint_only_and_who_signed_in():
    md = build_tool_context_md({SecretProvider.SHAREPOINT: _SHAREPOINT})
    assert "sharepoint-work" in md
    assert "someone@contoso.com" in md
    assert "read-only" in md
    assert "SharePoint only" in md


def test_integrations_policy_points_sharepoint_at_the_microsoft_skill():
    md = build_integrations_policy_md({SecretProvider.SHAREPOINT: _SHAREPOINT})
    assert "`--profile sharepoint-work`" in md
    assert "./skills/aai-microsoft/SKILL.md" in md
    assert "microsoft sharepoint files" in md


def test_config_toml_selected_sites_fetches_tokens_from_the_platform():
    toml = build_config_toml({SecretProvider.SHAREPOINT: _SELECTED_SITES}, sharepoint_token_url=_TOKEN_URL)
    block = toml[toml.index("[profiles.sharepoint-work]") :]
    assert block == (
        "[profiles.sharepoint-work]\n"
        'provider = "microsoft"\n'
        'auth_type = "token_url"\n'
        f'token_url = "{_TOKEN_URL}"\n'
        'api_token_secret = "agentfarm.ingest_key"\n'
    )


def test_config_toml_selected_sites_needs_the_token_url():
    with pytest.raises(ValueError):
        build_config_toml({SecretProvider.SHAREPOINT: _SELECTED_SITES})


def test_setup_sh_stores_the_platform_key_for_selected_sites():
    script = build_setup_sh([], store_platform_key=True)
    assert (
        "printf '%s' \"$INGEST_API_KEY\" | aai-cli --config /home/node/.config/aai-cli/config.toml "
        "secrets set agentfarm.ingest_key"
    ) in script


def test_setup_sh_selected_sites_removes_a_token_left_by_a_personal_sign_in():
    # Switching to selected sites must not leave the earlier person's refresh token in the store.
    script = build_setup_sh([], store_platform_key=True)
    assert "secrets remove microsoft.sharepoint_refresh_token" in script


def test_setup_sh_without_selected_sites_stores_no_platform_key():
    assert "agentfarm.ingest_key" not in build_setup_sh([SecretProvider.SHAREPOINT])


def test_build_env_carries_nothing_for_selected_sites():
    assert build_env({SecretProvider.SHAREPOINT: _SELECTED_SITES}) == {}


def test_tool_context_md_lists_the_granted_sites_and_what_is_unavailable():
    md = build_tool_context_md({SecretProvider.SHAREPOINT: _SELECTED_SITES})
    assert "https://contoso.sharepoint.com/sites/finance" in md
    assert "https://contoso.sharepoint.com/sites/legal" in md
    assert "read and write" in md
    assert "Excel" in md
    assert "admin@contoso.com" not in md


def test_integrations_policy_for_selected_sites_does_not_claim_a_signed_in_account():
    md = build_integrations_policy_md({SecretProvider.SHAREPOINT: _SELECTED_SITES})
    assert "`--profile sharepoint-work`" in md
    assert "signed-in account" not in md
    assert "granted sites" in md
