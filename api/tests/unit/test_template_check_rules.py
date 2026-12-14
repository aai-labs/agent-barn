import pytest

from api.domains.agents.runtime_policy import build_platform_policy_md
from api.domains.template_checks.checker import input_hash
from api.domains.template_checks.rules import CONNECT_LINK, SETTINGS_LINK, platform_rules

_AGENTS_MD = build_platform_policy_md(workspace_dir="/workspace", download_links=True, settings_url=SETTINGS_LINK)


def test_rules_are_the_words_agents_get():
    by_id = {rule.id: rule for rule in platform_rules()}
    assert len(by_id) == len(platform_rules())
    for rule_id in (
        "chat-commands",
        "plain-replies",
        "long-work",
        "one-question",
        "small-gaps",
        "credentials",
        "role-scope",
        "scheduled-silence",
        "scheduled-delivery",
        "sending-files",
    ):
        assert by_id[rule_id].text in _AGENTS_MD


@pytest.mark.parametrize("rule", platform_rules(), ids=lambda rule: rule.id)
def test_every_rule_has_text_and_a_statement_for_owners(rule):
    assert len(rule.text) > 80
    assert rule.statement.endswith(".")
    assert "http" not in rule.statement


def test_links_are_placeholders_so_no_suggestion_can_copy_an_address():
    text = "\n".join(rule.text for rule in platform_rules())
    assert SETTINGS_LINK in text
    assert CONNECT_LINK in text
    assert "agentbarn.example.com" not in text


def test_the_hash_changes_with_the_text_and_not_with_file_order():
    files = {"agents.md": "One.", "soul.md": "Two."}
    assert input_hash(files) == input_hash(dict(reversed(files.items())))
    assert input_hash(files) != input_hash({**files, "soul.md": "Three."})
