from api.domains.agents.runtime_policy import (
    build_chat_commands_policy_md,
    build_coworker_policy_md,
    build_file_delivery_policy_md,
    build_platform_policy_md,
    build_precedence_policy_md,
    build_role_scope_policy_md,
    build_scheduled_runs_policy_md,
)
from api.domains.custom_api.runtime import connect_policy_md

# --- build_precedence_policy_md -----------------------------------------------


def test_precedence_policy_md_puts_platform_sections_above_the_agents_own_text():
    md = build_precedence_policy_md()
    assert "## Platform rules" in md
    assert "Where your Role, SOUL or\nother text says otherwise, follow those sections." in md


def test_precedence_policy_md_leaves_the_job_and_custom_apis_to_the_agents_own_text():
    md = build_precedence_policy_md()
    assert "Two things stay with your own text" in md
    assert "what\nyour job is (see Role Scope)" in md
    assert "how to use a custom API" in md


def test_precedence_policy_md_is_runtime_neutral():
    md = build_precedence_policy_md()
    assert "Hermes" not in md
    assert "OpenClaw" not in md


# --- build_chat_commands_policy_md --------------------------------------------


def test_chat_commands_policy_md_is_always_emitted():
    # Unlike the integrations block, this policy has no precondition — an agent
    # with zero integrations still greets people and still must not advertise
    # commands it neither owns nor receives.
    md = build_chat_commands_policy_md()
    assert md.strip() != ""
    assert "## Chat Commands" in md


def test_chat_commands_policy_md_forbids_advertising_commands():
    md = build_chat_commands_policy_md()
    assert "/help" in md
    # The greeting is where this actually leaks, so it must be called out.
    assert "greeting" in md.lower()


def test_chat_commands_policy_md_is_runtime_neutral():
    # The same block ships to Hermes and OpenClaw agents; naming one runtime
    # would be wrong for the other.
    md = build_chat_commands_policy_md()
    assert "Hermes" not in md
    assert "OpenClaw" not in md


def test_chat_commands_policy_md_does_not_mention_profiles():
    # Guards the "no integrations configured" contract: AGENTS.md must stay free
    # of any `--profile` mapping when no secrets are set.
    assert "--profile" not in build_chat_commands_policy_md()


# --- build_role_scope_policy_md -----------------------------------------------


def test_role_scope_policy_md_is_always_emitted():
    # Like the chat-commands block, this has no precondition — an agent can be
    # coaxed out of its lane whether or not it has any integration configured.
    md = build_role_scope_policy_md()
    assert md.strip() != ""
    assert "## Role Scope" in md


def test_role_scope_policy_md_keeps_small_tasks_that_serve_the_role_in_scope():
    md = build_role_scope_policy_md()
    assert "helps someone with a goal that job serves" in md
    assert "small related tasks that move it forward" in md
    assert "one short, friendly sentence" in md


def test_role_scope_policy_md_instructs_decline_and_redirect():
    # A single-purpose agent generated ASCII art on request. The block has to say
    # what to do instead, not merely that the request is unrelated.
    md = build_role_scope_policy_md().lower()
    assert "out of scope" in md
    assert "decline" in md


def test_role_scope_policy_md_closes_the_coaxing_paths():
    # The reported bug was plain compliance, but "you can clearly do it" and
    # "just a small one" are the follow-ups that reopen it.
    md = build_role_scope_policy_md().lower()
    assert "able to" in md
    assert "persistence" in md


def test_role_scope_policy_md_names_no_specific_role():
    # The block ships to every agent and defers to whatever Role/SOUL the agent
    # was given, so a broad template (general-purpose) stays broad and a narrow
    # one stays narrow. Naming any concrete role here would break that.
    md = build_role_scope_policy_md()
    for role_word in ("Documentation", "Confluence", "Jira", "Scrum", "Code Review", "Email"):
        assert role_word not in md


def test_role_scope_policy_md_is_runtime_neutral():
    # The same block ships to Hermes and OpenClaw agents; naming one runtime
    # would be wrong for the other.
    md = build_role_scope_policy_md()
    assert "Hermes" not in md
    assert "OpenClaw" not in md


def test_role_scope_policy_md_does_not_mention_profiles():
    # Same "no integrations configured" contract the chat-commands block guards.
    assert "--profile" not in build_role_scope_policy_md()


# --- build_file_delivery_policy_md --------------------------------------------


def test_file_delivery_policy_md_is_empty_without_a_native_chat_connection():
    """Gateway-owned Connections send text only; promising an attachment there would
    have the agent report a file the user never receives."""
    assert build_file_delivery_policy_md(None) == ""


def test_file_delivery_policy_md_tells_agents_how_to_attach_a_file():
    """Producing a file is only half the job: the runtimes attach on an explicit MEDIA:
    token, so naming the file in prose silently sends text and no attachment."""
    md = build_file_delivery_policy_md("/workspace")
    assert "MEDIA:<absolute path>" in md
    assert "/workspace" in md
    # The failure mode is silent, so the instruction has to be explicit about it.
    assert "does **not** attach" in md


def test_attaching_a_produced_file_is_the_default_not_a_request():
    """Explaining the mechanism was not enough — agents described where they saved the file
    and waited to be asked for it. Attaching has to read as standing behaviour."""
    md = build_file_delivery_policy_md("/workspace")
    assert "Always send back a file you produced" in md
    assert "do not wait to be asked" in md


def test_attach_token_is_documented_on_its_own_line_for_both_runtimes():
    """Both runtimes parse MEDIA:, but OpenClaw also has a line-start-only extractor, so a
    token buried mid-sentence would be dropped there while working on Hermes."""
    md = build_file_delivery_policy_md("/workspace")
    assert "on its own line" in md
    # The worked example must itself put the token at the start of a line.
    assert "\nMEDIA:/workspace/q1-report.xlsx\n" in md


def test_file_delivery_policy_md_is_runtime_neutral():
    md = build_file_delivery_policy_md("/workspace")
    assert "Hermes" not in md
    assert "OpenClaw" not in md


# --- build_scheduled_runs_policy_md --------------------------------------------


def test_scheduled_runs_policy_md_names_no_reply_as_the_only_silence_marker():
    """`NO_REPLY` is the one marker both runtimes suppress; OpenClaw posts `[SILENT]`
    and Hermes posts `HEARTBEAT_OK` verbatim, so the rule must override them."""
    md = build_scheduled_runs_policy_md()
    assert "must be exactly `NO_REPLY`" in md
    assert "Use `NO_REPLY` even where other" in md
    assert "`NO REPLY`" not in md
    assert "`SILENT`" not in md


def test_scheduled_runs_policy_md_does_not_route_sends_through_the_deprecated_client():
    """Chat platforms run in the runtimes' own gateways; telling agents to use
    `agentbarn-message` and to avoid the message tool in cron made them refuse
    sends their gateway supports, such as a scheduled header plus thread reply."""
    md = build_scheduled_runs_policy_md()
    assert "agentbarn-message" not in md
    assert "Do not call the message tool" not in md
    assert "Do not use the message tool" not in md


def test_scheduled_runs_policy_md_makes_the_final_response_the_send_when_no_tool_exists():
    """Hermes cron runs have no send tool, so a template step that says "send the team
    lead a message" left agents hunting for the retired client and delivering a
    complaint about it. Without a tool, the message itself is the final response."""
    md = build_scheduled_runs_policy_md()
    assert "no tool for sending a message" in md
    assert "no command or script to\nlook for" in md
    assert "write that message as your final response" in md
    assert "Do not mention the missing tool" in md


# --- build_coworker_policy_md ------------------------------------------------

_SETTINGS_URL = "https://agentbarn.example.com/dashboard/org/agents/agent/configuration?section=keys"
_FORBIDDEN = ("curl ", "AF_GATEWAY", "Authorization", "Bearer", "$")


def test_coworker_policy_md_takes_precedence_over_template_wording():
    md = build_coworker_policy_md(attachments=False, download_links=False, settings_url=_SETTINGS_URL)
    assert "## Working with people" in md
    assert "Where your Role, SOUL or another section says otherwise on these\npoints, follow this section." in md


def test_coworker_policy_md_keeps_internals_out_of_chat():
    md = build_coworker_policy_md(attachments=False, download_links=False, settings_url=_SETTINGS_URL)
    assert "never a cron expression" in md
    assert "logs, error traces, internal IDs" in md


def test_coworker_policy_md_asks_one_question_or_states_the_assumption():
    md = build_coworker_policy_md(attachments=False, download_links=False, settings_url=_SETTINGS_URL)
    assert "ask the one question\n  that matters most" in md
    assert "Never send a list of questions, except the\n" in md
    assert "state it in one line" in md


def test_coworker_policy_md_allows_the_short_setup_list_once_in_one_message():
    md = build_coworker_policy_md(attachments=False, download_links=False, settings_url=_SETTINGS_URL)
    assert (
        "Never send a list of questions, except the\n"
        "  short list your setup steps give you for first-time setup, sent once in one message."
    ) in md


def test_coworker_policy_md_sends_people_to_the_settings_link_for_credentials():
    md = build_coworker_policy_md(attachments=False, download_links=False, settings_url=_SETTINGS_URL)
    assert f"\n  {_SETTINGS_URL}\n" in md
    assert "never accept one there" in md
    assert "never repeat it, use it or keep it" in md
    assert "Tell them to\n  revoke it" in md
    assert '"Connecting an API" if your\n  instructions have that section' in md


def test_connecting_an_api_leaves_services_with_an_integration_to_the_settings_link():
    settings_url = "https://agentbarn.example.com/dashboard/org/agents/agent/configuration?section=keys"
    md = connect_policy_md("https://agentbarn.example.com/connect/org/agent", settings_url)
    assert "GitHub, GitLab, Bitbucket, Jira, Confluence" in md
    assert f"even when someone pastes its credential:\n\n{settings_url}\n" in md
    assert md.index(settings_url) < md.index("Everything below is only for an API or web service with no integration")
    assert md.index("Everything below") < md.index("/connect/org/agent")


def test_coworker_policy_md_puts_long_work_in_a_file_only_when_files_can_be_sent():
    with_files = build_coworker_policy_md(attachments=True, download_links=True, settings_url=_SETTINGS_URL)
    without_files = build_coworker_policy_md(attachments=False, download_links=False, settings_url=_SETTINGS_URL)
    assert "**Put long work in a file.**" in with_files
    assert "under 100 words" in with_files
    assert "long work" not in without_files.lower()


def test_coworker_policy_md_with_download_links_only_names_only_that_section():
    md = build_coworker_policy_md(attachments=False, download_links=True, settings_url=_SETTINGS_URL)
    assert '"Files and download links" section describes, and give the gist in chat' in md
    assert "Sending Files" not in md


def test_coworker_policy_md_with_attachments_only_keeps_the_full_answer_where_it_cannot_attach():
    md = build_coworker_policy_md(attachments=True, download_links=False, settings_url=_SETTINGS_URL)
    assert '"Sending Files" describes when you reply in Slack, Discord or Telegram, and give the' in md
    assert "gist in chat in under 100 words. Where you can't attach it, such as in Web Chat," in md
    assert "give the full answer in chat." in md
    assert "In chat, give the gist" not in md
    assert "Files and download links" not in md


def test_coworker_policy_md_with_both_publishes_a_link_where_it_cannot_attach():
    md = build_coworker_policy_md(attachments=True, download_links=True, settings_url=_SETTINGS_URL)
    assert '"Sending Files" describes. Elsewhere, such as in Web Chat, publish it as' in md
    assert '"Files and download links" describes and send the link.' in md


def test_platform_policy_md_takes_attachments_from_the_workspace():
    without_chat = build_platform_policy_md(workspace_dir=None, download_links=True, settings_url=_SETTINGS_URL)
    assert "Sending Files" not in without_chat


def test_coworker_policy_md_saves_standing_instructions_before_confirming():
    md = build_coworker_policy_md(attachments=False, download_links=False, settings_url=_SETTINGS_URL)
    assert "**Remember what you're told.**" in md
    assert "save it before you confirm" in md
    assert "Never say you've saved something unless the save succeeded." in md


def test_coworker_policy_md_keeps_memory_out_of_files_rewritten_on_start():
    md = build_coworker_policy_md(attachments=False, download_links=False, settings_url=_SETTINGS_URL)
    assert "USER.md or MEMORY.md" in md
    assert "AGENTS.md, SOUL.md, TOOLS.md, IDENTITY.md, BOOT.md or HEARTBEAT.md" in md
    assert "replaced every time you start" in md


def test_coworker_policy_md_is_runtime_neutral():
    md = build_coworker_policy_md(attachments=True, download_links=True, settings_url=_SETTINGS_URL)
    assert "Hermes" not in md
    assert "OpenClaw" not in md


# --- build_platform_policy_md --------------------------------------------------


def test_platform_policy_md_joins_the_blocks_in_a_fixed_order():
    assert build_platform_policy_md(workspace_dir="/workspace", download_links=True, settings_url=_SETTINGS_URL) == (
        build_precedence_policy_md()
        + build_file_delivery_policy_md("/workspace")
        + build_chat_commands_policy_md()
        + build_coworker_policy_md(attachments=True, download_links=True, settings_url=_SETTINGS_URL)
        + build_role_scope_policy_md()
        + build_scheduled_runs_policy_md()
    )


def test_platform_policy_md_leaves_out_file_delivery_without_a_workspace():
    md = build_platform_policy_md(workspace_dir=None, download_links=False, settings_url=_SETTINGS_URL)
    assert "## Sending Files" not in md
    assert md.startswith(build_precedence_policy_md() + build_chat_commands_policy_md())


def test_platform_policy_md_avoids_text_the_hermes_context_scanner_blocks():
    md = build_platform_policy_md(workspace_dir="/workspace", download_links=True, settings_url=_SETTINGS_URL)
    for forbidden in _FORBIDDEN:
        assert forbidden not in md
