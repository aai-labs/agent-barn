"""Platform mentions in shared messages.

Slack and Discord store a mention as markup holding the person's user id
(``<@U0BTM606Z1R>``, ``<@123456>``). A Shared Transcript never publishes sender ids,
so each mention becomes "@someone", or "@{Agent}" for the Agent's own.

The Agent's own platform id is not stored for runtime-owned Connections, so it is
inferred: the id that opens people's messages to the Agent but never sends one.

The rest of the platform's markup is rewritten too, so no channel, group or role is
named and no id is left: channel links read "#a-channel", user groups "@a-group",
Discord roles "@a-role". Links keep their label (or the address), except an address in
the Slack workspace or a Discord message link, which names the workspace or server and
its channels: those become "[Slack link]" and "[Discord link]". Discord custom emoji keep
their name and slash commands theirs.

Inside code (a fenced block or an inline span) text is meant literally, so only markup
that carries an id is rewritten there: a mention, channel, group, role, emoji, command,
workspace address or message link. Brackets around a link, ``<!here>`` and the like are
left as written.
"""

import re
from collections import Counter
from collections.abc import Callable, Sequence

from api.domains.conversations.models import AgentChatMessage, MessageDirection

_MENTIONS = {
    "slack": re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>"),
    "discord": re.compile(r"<@!?(\d+)>"),
}

_CODE = re.compile(r"(```[\s\S]*?(?:```|$)|`[^`\n]*`)")

_SLACK_WORKSPACE_URL = re.compile(r"https?://(?:[\w-]+\.)+slack\.com/[^\s<>|]*")
_DISCORD_CHANNEL_URL = re.compile(r"https?://(?:[\w-]+\.)?discord(?:app)?\.com/channels/[^\s<>|]*")

_OTHER_MARKUP: dict[str, list[tuple[re.Pattern[str], str, bool]]] = {
    "slack": [
        (re.compile(r"<#[CGD][A-Z0-9]+(?:\|[^>]*)?>"), "#a-channel", True),
        (re.compile(r"<!subteam\^[A-Z0-9]+(?:\|[^>]*)?>"), "@a-group", True),
        (re.compile(r"<!(here|channel|everyone)(?:\|[^>]*)?>"), r"@\1", False),
        # Any other special: its fallback text (a date's "Feb 18"), or nothing.
        (re.compile(r"<![^|>]*\|([^>]+)>"), r"\1", False),
        (re.compile(r"<![^>]*>"), "", False),
        (re.compile(r"<(?:https?|mailto):[^|>]+\|([^>]+)>"), r"\1", False),
        (re.compile(r"<mailto:([^|>]+)>"), r"\1", False),
        (re.compile(r"<(https?:[^|>]+)>"), r"\1", False),
        # Any other scheme (slack://, tel:): its label, or a placeholder, never the target.
        (re.compile(r"<[a-z][\w+.-]*:[^|>]*\|([^>]+)>"), r"\1", False),
        (re.compile(r"<[a-z][\w+.-]*:[^>]*>"), "[link]", False),
        # In code, only the schemes that name a workspace or a person are hidden.
        (re.compile(r"<(?:slack|tel|sms|callto|skype):[^>]*>"), "[link]", True),
        # A workspace address names the workspace and its channels: a permalink, a file.
        (_SLACK_WORKSPACE_URL, "[Slack link]", True),
    ],
    "discord": [
        (re.compile(r"<@&\d+>"), "@a-role", True),
        (re.compile(r"<#\d+>"), "#a-channel", True),
        (re.compile(r"<a?:(\w+):\d+>"), r":\1:", True),
        (re.compile(r"</([\w -]+):\d+>"), r"/\1", True),
        (re.compile(r"<sound:\d+:\d+>"), "[sound]", True),
        (re.compile(r"<(https?:[^>]+)>"), r"\1", False),
        # A message link names the server and channel by id.
        (_DISCORD_CHANNEL_URL, "[Discord link]", True),
    ],
}


def mention_rewriter(platform_key: str, messages: Sequence[AgentChatMessage], agent_name: str) -> Callable[[str], str]:
    """A function that rewrites ``platform_key``'s mentions in a message's text, with the
    Agent's own id inferred from ``messages`` (the whole location, not just a range)."""
    pattern = _MENTIONS.get(platform_key)
    if pattern is None:
        return lambda text: text
    other_markup = _OTHER_MARKUP.get(platform_key, [])
    senders = {message.sender_id for message in messages if message.sender_id}
    openers = Counter(
        match.group(1)
        for message in messages
        if message.direction == MessageDirection.INBOUND
        and (match := pattern.match(message.content.lstrip())) is not None
        and match.group(1) not in senders
    )
    agent_id = openers.most_common(1)[0][0] if openers else None

    def rewrite_part(text: str, in_code: bool) -> str:
        text = pattern.sub(lambda match: f"@{agent_name}" if match.group(1) == agent_id else "@someone", text)
        for markup, replacement, carries_id in other_markup:
            if carries_id or not in_code:
                text = markup.sub(replacement, text)
        return text

    def rewrite(text: str) -> str:
        parts = _CODE.split(text)
        # split() with one group alternates text and code: odd indexes are code.
        return "".join(rewrite_part(part, in_code=index % 2 == 1) for index, part in enumerate(parts))

    return rewrite
