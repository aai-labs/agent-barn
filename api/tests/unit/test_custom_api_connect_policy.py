"""The AGENTS.md section that has an Agent send its connection link instead of taking keys in chat."""

from hamcrest import assert_that, contains_string

from api.domains.custom_api.runtime import SYNC_COMMAND, connect_policy_md

FORM_URL = "https://agentbarn.test/connect/org/agent"
SETTINGS_URL = "https://agentbarn.test/dashboard/org/agents/agent/configuration?section=keys"


def test_any_request_to_connect_an_api_gets_the_link_even_without_a_credential_mentioned():
    # On staging, "I would like to connect https://httpbin.org" got a clarifying question:
    # the section only covered APIs that need a key, and that request named none.
    policy = connect_policy_md(FORM_URL, SETTINGS_URL)
    assert_that(policy, contains_string("When someone asks you to connect, set up or integrate one"))
    assert_that(policy, contains_string("do not ask what kind of integration"))
    assert_that(policy, contains_string("Send it even if you are not sure the API needs a credential"))
    assert_that(policy, contains_string("Never ask for a credential in chat and never accept one there"))
    assert_that(policy, contains_string(f"\n{FORM_URL}\n"))
    assert_that(policy, contains_string(SYNC_COMMAND))
