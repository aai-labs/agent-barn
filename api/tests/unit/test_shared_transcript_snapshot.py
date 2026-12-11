from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi import HTTPException
from hamcrest import assert_that, contains_string, equal_to

from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.events.catalog import EVENT_REGISTRY, PRODUCT_ANALYTICS_HANDLER, SECURITY_AUDIT_HANDLER
from api.domains.shared_transcripts.mentions import mention_rewriter
from api.domains.shared_transcripts.models import MAX_SHARED_MESSAGES
from api.domains.shared_transcripts.rate_limit import PER_LINK_BURST, PublicReadRateLimiter
from api.domains.shared_transcripts.service import default_title, select_messages, snapshot_messages


def _message(direction: MessageDirection, sender_id: str | None, content: str = "hi") -> AgentChatMessage:
    return AgentChatMessage(
        agent_id=uuid4(),
        connection_id=uuid4(),
        openclaw_msg_id=str(uuid4()),
        session_key="s",
        channel_id="c",
        direction=direction,
        sender_id=sender_id,
        sender_name=f"name-{sender_id}" if sender_id else None,
        content=content,
        occurred_at=datetime.now(UTC),
    )


def test_senders_are_numbered_by_first_appearance_and_the_agent_is_not_numbered():
    messages = [
        _message(MessageDirection.INBOUND, "bob"),
        _message(MessageDirection.OUTBOUND, None),
        _message(MessageDirection.INBOUND, "alice"),
        _message(MessageDirection.INBOUND, "bob"),
    ]

    labels = [(m.from_agent, m.sender_label) for m in snapshot_messages(messages)]

    assert_that(
        labels,
        equal_to([(False, "User 1"), (True, ""), (False, "User 2"), (False, "User 1")]),
    )


def test_in_a_web_chat_thread_every_message_not_from_the_agent_is_the_sharers():
    messages = [
        _message(MessageDirection.INBOUND, "me"),
        _message(MessageDirection.OUTBOUND, None),
        _message(MessageDirection.INBOUND, None),
    ]

    labels = [m.sender_label for m in snapshot_messages(messages, sharer_label="Ada")]

    assert_that(labels, equal_to(["Ada", "", "Ada"]))


def _window(count: int) -> list[AgentChatMessage]:
    return [_message(MessageDirection.INBOUND, "me", content=f"m{i}") for i in range(count)]


def _contents(messages: list[AgentChatMessage]) -> list[str]:
    return [m.content for m in messages]


def test_without_a_range_the_whole_window_is_selected():
    window = _window(3)
    assert_that(
        _contents(select_messages(window, first_id=None, last_id=None, excluded_ids=[])), equal_to(["m0", "m1", "m2"])
    )


def test_a_range_selects_consecutive_messages_minus_exclusions():
    window = _window(6)
    selected = select_messages(window, first_id=window[1].id, last_id=window[4].id, excluded_ids=[window[2].id])
    assert_that(_contents(selected), equal_to(["m1", "m3", "m4"]))


def test_a_range_spans_at_most_500_messages_even_with_exclusions():
    window = _window(MAX_SHARED_MESSAGES + 1)
    with pytest.raises(HTTPException) as error:
        select_messages(window, first_id=None, last_id=None, excluded_ids=[window[0].id])
    assert_that(error.value.detail, contains_string("at most 500 messages"))
    assert_that(
        len(select_messages(window, first_id=window[1].id, last_id=None, excluded_ids=[])),
        equal_to(MAX_SHARED_MESSAGES),
    )


@pytest.mark.parametrize(
    ("first", "last", "excluded", "detail"),
    [
        (3, 1, [], "start before it ends"),
        (None, None, ["outside"], "inside the range"),
        (1, 2, [0], "inside the range"),
        (1, 1, [1], "at least one message"),
        ("gone", None, [], "no longer in this thread"),
    ],
)
def test_an_invalid_selection_is_refused(first, last, excluded, detail):
    window = _window(4)

    def resolve(value):
        if value is None:
            return None
        return window[value].id if isinstance(value, int) else uuid4()

    with pytest.raises(HTTPException) as error:
        select_messages(
            window,
            first_id=resolve(first),
            last_id=resolve(last),
            excluded_ids=[resolve(value) for value in excluded],
        )
    assert_that(error.value.status_code, equal_to(400))
    assert_that(error.value.detail, contains_string(detail))


def test_an_empty_window_has_nothing_to_share():
    with pytest.raises(HTTPException) as error:
        select_messages([], first_id=None, last_id=None, excluded_ids=[])
    assert_that(error.value.detail, contains_string("no messages"))


def test_the_default_title_is_the_first_message_collapsed_and_shortened():
    assert_that(default_title("  hello\n\n world "), equal_to("hello world"))
    assert_that(default_title("x" * 200), equal_to("x" * 80 + "…"))


def test_a_link_is_limited_to_its_burst_and_then_refills():
    limiter = PublicReadRateLimiter()
    waits = [limiter.take_link("hash", now=0.0) for _ in range(int(PER_LINK_BURST) + 1)]

    assert_that(waits[:-1], equal_to([0.0] * int(PER_LINK_BURST)))
    assert_that(waits[-1] > 0, equal_to(True))
    assert_that(limiter.take_link("hash", now=1.0), equal_to(0.0))
    assert_that(limiter.take_link("other", now=0.0), equal_to(0.0))


@pytest.mark.parametrize(
    ("event_name", "expected"),
    [
        # Creating a share also counts as a feature use in product analytics.
        ("shared_transcript.created", (SECURITY_AUDIT_HANDLER, PRODUCT_ANALYTICS_HANDLER)),
        ("shared_transcript.revoked", (SECURITY_AUDIT_HANDLER,)),
        ("shared_transcript.taken_down", (SECURITY_AUDIT_HANDLER,)),
    ],
)
def test_shared_transcript_events_reach_the_security_audit(event_name, expected):
    handler_names = {d.event_name: d.handler_names for d in EVENT_REGISTRY.list_definitions() if d.schema_version == 1}

    assert_that(handler_names.get(event_name), equal_to(expected))


@pytest.mark.parametrize(
    ("platform_key", "text", "expected"),
    [
        ("slack", "see <#C0123ABCD|acme-incident-war-room> and <#C0456>", "see #a-channel and #a-channel"),
        ("slack", "<!subteam^S0123|@acme-oncall> please look", "@a-group please look"),
        ("slack", "<!here> <!channel> <!everyone>", "@here @channel @everyone"),
        (
            "slack",
            "mail <mailto:bob@acme.com|bob@acme.com> or <https://acme.com/x|the doc>",
            "mail bob@acme.com or the doc",
        ),
        ("slack", "<https://acme.com/x>", "https://acme.com/x"),
        ("discord", "ping <@&123456> in <#789012>", "ping @a-role in #a-channel"),
        ("discord", "<:party:123456789> done", ":party: done"),
        (
            "slack",
            (
                "see <https://acme-corp.slack.com/archives/C0123ABCD/p1700000000000100> and "
                "<https://acme-corp.slack.com/archives/C0123ABCD/p17|https://acme-corp.slack.com/archives/C0123ABCD/p17>"
            ),
            "see [Slack link] and [Slack link]",
        ),
        ("slack", "<https://acme-corp.slack.com/files/U1/F2|the deck>", "the deck"),
        ("slack", "<slack://channel?team=T0123&id=C0123|open it> or <tel:+15551234>", "open it or [link]"),
        (
            "slack",
            "<zoommtg://zoom.us/join?confno=1&pwd=secret|Join> or <ftp://files.internal/x>",
            "Join or [link]",
        ),
        ("slack", "in <#D0123ABCD>", "in #a-channel"),
        ("slack", "<!date^1392734382^{date_short}|Feb 18> and <!date^1392734382^{date}>", "Feb 18 and "),
        (
            "discord",
            "<https://discord.com/channels/111/222/333> and https://discordapp.com/channels/1/2",
            "[Discord link] and [Discord link]",
        ),
        ("discord", "run </deploy:1099> <sound:1:2>", "run /deploy [sound]"),
        # Addresses that name a workspace, server, chat or person by name, id or number.
        (
            "slack",
            "<https://acme-corp.slack.com> and https://slack.com/app_redirect?team=T01&channel=C02.",
            "[Slack link] and [Slack link].",
        ),
        (
            "slack",
            "https://files.slack.com/files-pri/T01-F02/x.png https://slack-files.com/T01-F02-abc",
            "[Slack link] [Slack link]",
        ),
        (
            "discord",
            "https://cdn.discordapp.com/attachments/222/333/x.png https://media.discordapp.net/attachments/222/3/y.png",
            "[Discord link] [Discord link]",
        ),
        (
            "discord",
            "join https://discord.gg/acme or https://discord.com/invite/acme",
            "join [Discord link] or [Discord link]",
        ),
        (
            "telegram",
            "ask https://t.me/jane_doe or tg://user?id=123456 or telegram.me/acme_team",
            "ask [Telegram link] or [Telegram link] or [Telegram link]",
        ),
        ("agentbarn_telegram", "`t.me/jane_doe`", "`[Telegram link]`"),
        (
            "whatsapp",
            "text https://wa.me/14155551234 or https://api.whatsapp.com/send?phone=14155551234",
            "text [WhatsApp link] or [WhatsApp link]",
        ),
        ("whatsapp", "join https://chat.whatsapp.com/AbCdEf123", "join [WhatsApp link]"),
        (
            "teams",
            "see https://teams.microsoft.com/l/message/19:abc@thread.v2/1700?tenantId=t1 now",
            "see [Teams link] now",
        ),
        # Case doesn't matter in a host, and a phone keyboard capitalises the first word.
        ("telegram", "T.me/jane_doe is me, HTTPS://T.ME/jane_doe", "[Telegram link] is me, [Telegram link]"),
        ("whatsapp", "https://Wa.me/14155551234 or wa.me/14155551234", "[WhatsApp link] or [WhatsApp link]"),
        ("discord", "https://Discord.gg/acme", "[Discord link]"),
        ("slack", "https://Acme.Slack.com/archives/C01", "[Slack link]"),
        (
            "teams",
            "https://Teams.microsoft.com/l/chat/0/0?users=jane@acme.com and https://teams.live.com/meet/123",
            "[Teams link] and [Teams link]",
        ),
        # More addresses that name a person, chat or workspace.
        (
            "whatsapp",
            "https://web.whatsapp.com/send?phone=14155551234 whatsapp://send?phone=14155551234",
            "[WhatsApp link] [WhatsApp link]",
        ),
        ("telegram", "https://web.telegram.org/k/#@jane_doe", "[Telegram link]"),
        ("discord", "https://discord.com/users/80351110224678912", "[Discord link]"),
        ("slack", "https://acme.slack-gov.com/archives/C01", "[Slack link]"),
        ("teams", "https://teams.cloud.microsoft/l/chat/0/0", "[Teams link]"),
        # Another site whose name merely ends like one.
        ("telegram", "see best-t.me/foo", "see best-t.me/foo"),
        # Other sites stay.
        (
            "slack",
            "https://slack.example.org/x and https://notslack.com",
            "https://slack.example.org/x and https://notslack.com",
        ),
    ],
)
def test_platform_markup_other_than_people_never_names_a_channel_or_group(platform_key, text, expected):
    assert_that(mention_rewriter(platform_key, [], "Ella")(text), equal_to(expected))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("run `curl <https://api.example.com/v1>` <!here>", "run `curl <https://api.example.com/v1>` @here"),
        (
            '```\nxml <xsl:template match="/"> and <!-- note -->\n```',
            '```\nxml <xsl:template match="/"> and <!-- note -->\n```',
        ),
        (
            "```\nping <@U0123> in <#C0456> at https://acme.slack.com/archives/C0456\n```",
            "```\nping @someone in #a-channel at [Slack link]\n```",
        ),
        ("an unclosed ```\n<https://x.dev> <@U0123>", "an unclosed ```\n<https://x.dev> @someone"),
    ],
)
def test_code_is_left_as_written_except_for_markup_carrying_an_id(text, expected):
    assert_that(mention_rewriter("slack", [], "Ella")(text), equal_to(expected))


@pytest.mark.parametrize(
    ("platform_key", "text", "expected"),
    [
        ("teams", "<at>Jane Doe</at> can you check with <at>Bob</at>?", "@someone can you check with @someone?"),
        ("teams", '<at id="0">Jane\nDoe</at> ok', "@someone ok"),
        ("whatsapp", "@14155551234 and @+447700900123, see you", "@someone and @someone, see you"),
        (
            "whatsapp",
            "mail jane@14155551234.com, or call 14155551234",
            "mail jane@14155551234.com, or call 14155551234",
        ),
        ("telegram", "@jane_doe and @Bob_Smith1, thanks", "@someone and @someone, thanks"),
        ("agentbarn_telegram", "ask @jane_doe", "ask @someone"),
        ("telegram", "write to jane@example.com, @abc is too short", "write to jane@example.com, @abc is too short"),
    ],
)
def test_teams_whatsapp_and_telegram_mentions_never_name_anyone(platform_key, text, expected):
    assert_that(mention_rewriter(platform_key, [], "Ella")(text), equal_to(expected))


@pytest.mark.parametrize(
    ("platform_key", "opener", "text", "expected"),
    [
        ("teams", "<at>Ella</at> hi", "thanks <at>Ella</at>, and <at>Jane</at>", "thanks @Ella, and @someone"),
        ("whatsapp", "@14155550000 hi", "ask @14155550000 or @14155551234", "ask @Ella or @someone"),
        ("telegram", "@ella_helper_bot hi", "ask @ella_helper_bot or @jane_doe", "ask @Ella or @someone"),
    ],
)
def test_the_agents_own_mention_is_its_name(platform_key, opener, text, expected):
    messages = [
        _message(MessageDirection.INBOUND, "person-1", opener),
        _message(MessageDirection.INBOUND, "person-2", opener),
    ]
    assert_that(mention_rewriter(platform_key, messages, "Ella")(text), equal_to(expected))


def test_a_telegram_person_opening_messages_is_not_taken_for_the_agent():
    messages = [
        _message(MessageDirection.INBOUND, "1", "@jane_doe look"),
        _message(MessageDirection.INBOUND, "2", "@jane_doe ok"),
    ]
    assert_that(mention_rewriter("telegram", messages, "Ella")("@jane_doe"), equal_to("@someone"))


def test_telegram_code_keeps_decorators():
    text = "use `@dataclass` and\n```\n@property\ndef name(self): ...\n```"
    assert_that(mention_rewriter("telegram", [], "Ella")(text), equal_to(text))


def test_a_teams_person_opening_messages_is_not_taken_for_the_agent():
    # Teams stores no mention of the Agent's own (the plugin strips it), so openers are people.
    messages = [
        _message(MessageDirection.INBOUND, "1", "<at>Jane Doe</at> can you approve?"),
        _message(MessageDirection.INBOUND, "2", "<at>Jane Doe</at> ping"),
    ]
    rewrite = mention_rewriter("teams", messages, "Ella")
    assert_that(rewrite("<at>Jane Doe</at> can you approve?"), equal_to("@someone can you approve?"))
    assert_that(rewrite("ask <at>ella</at>"), equal_to("ask @Ella"))


def test_a_whatsapp_person_is_known_by_their_number_whatever_form_their_id_takes():
    messages = [
        _message(MessageDirection.INBOUND, "14155551234@s.whatsapp.net", "hello all"),
        _message(MessageDirection.INBOUND, "447700900123@s.whatsapp.net", "@14155551234 can you check?"),
        _message(MessageDirection.INBOUND, "447700900123@s.whatsapp.net", "@14155551234 any news?"),
    ]
    assert_that(mention_rewriter("whatsapp", messages, "Ella")("@14155551234 ok"), equal_to("@someone ok"))
