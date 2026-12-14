import pytest

from api.domains.templates.defaults import DEFAULT_AGENTS_MD, DEFAULT_BOOT_MD, DEFAULT_USER_MD
from api.domains.templates.predefined.loader import DEFAULTS_DIR, SEEDS_DIR

_DEFAULT_AGENTS_SOURCES = {
    "custom-template default": DEFAULT_AGENTS_MD,
    "predefined seed default": (DEFAULTS_DIR / "agents.md").read_text(),
}
_DEFAULT_USER_SOURCES = {
    "custom-template default": DEFAULT_USER_MD,
    "predefined seed default": (DEFAULTS_DIR / "user.md").read_text(encoding="utf-8"),
}
_DEFAULT_BOOT_SOURCES = {
    "custom-template default": DEFAULT_BOOT_MD,
    "predefined seed default": (DEFAULTS_DIR / "boot.md").read_text(encoding="utf-8"),
}
_WITH_OLD_BOOT_LINE = ("code-reviewer", "documentation-agent", "email-reminder", "jira-task-helper", "scrum-master")
_CHAT_THREAD_LINE = "**Stay silent (HEARTBEAT_OK) when:**"


@pytest.mark.parametrize("source", _DEFAULT_AGENTS_SOURCES.values(), ids=_DEFAULT_AGENTS_SOURCES.keys())
def test_default_agents_md_keeps_lessons_where_a_restart_preserves_them(source: str) -> None:
    """Both runtimes copy AGENTS.md and TOOLS.md from configuration on every start and
    rebuild skills from the database, so a lesson written there is silently lost."""
    assert "update AGENTS.md, TOOLS.md, or the relevant skill" not in source
    assert "When you learn a lesson → write it to `MEMORY.md`" in source


@pytest.mark.parametrize("source", _DEFAULT_AGENTS_SOURCES.values(), ids=_DEFAULT_AGENTS_SOURCES.keys())
def test_default_agents_md_never_keeps_a_credential(source: str) -> None:
    assert "unless asked to keep them" not in source
    assert "Never keep passwords, tokens or API keys, even if someone asks you to." in source


@pytest.mark.parametrize("template", sorted(path.name for path in SEEDS_DIR.iterdir() if path.is_dir()))
def test_platform_templates_end_a_quiet_scheduled_run_with_no_reply(template: str) -> None:
    lines = [
        line
        for path in sorted((SEEDS_DIR / template).glob("*.md"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if "HEARTBEAT_OK" in line and line != _CHAT_THREAD_LINE
    ]
    assert lines == []


def test_jira_task_helper_asks_one_question_and_states_small_assumptions() -> None:
    template = SEEDS_DIR / "jira-task-helper"
    agents = " ".join((template / "agents.md").read_text(encoding="utf-8").split())
    soul = " ".join((template / "soul.md").read_text(encoding="utf-8").split())
    assert "in one compact message" not in agents
    assert "ask the one question that matters most and wait for the answer" in agents
    assert "make a sensible choice and say so in the draft" in agents
    assert "ask — don't guess" not in soul
    assert "make a sensible choice and say so in the draft" in soul


@pytest.mark.parametrize("source", _DEFAULT_USER_SOURCES.values(), ids=_DEFAULT_USER_SOURCES.keys())
def test_default_user_md_leaves_unclear_requests_to_the_platform_rules(source: str) -> None:
    assert "Treat each requester as a colleague." in source
    assert "rather than guessing" not in source


@pytest.mark.parametrize("source", _DEFAULT_BOOT_SOURCES.values(), ids=_DEFAULT_BOOT_SOURCES.keys())
def test_default_boot_md_names_the_one_silent_reply_every_runtime_suppresses(source: str) -> None:
    assert (
        "If a startup task has already sent its message with the message tool, reply with exactly\n`NO_REPLY`."
        in source
    )
    assert "no_reply" not in source


@pytest.mark.parametrize("template", _WITH_OLD_BOOT_LINE)
def test_platform_templates_stay_silent_only_after_their_message_was_sent(template: str) -> None:
    source = " ".join((SEEDS_DIR / template / "boot.md").read_text(encoding="utf-8").split())
    assert "has already sent its message with the message tool, reply with exactly `NO_REPLY`" in source
    assert "no_reply" not in source
