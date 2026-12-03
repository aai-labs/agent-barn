"""Platform mentions in shared messages.

Slack and Discord store a mention as markup holding the person's user id
(``<@U0BTM606Z1R>``, ``<@123456>``). A Shared Transcript never publishes sender ids,
so each mention becomes "@someone", or "@{Agent}" for the Agent's own.

The Agent's own platform id is not stored for runtime-owned Connections, so it is
inferred: the id that opens people's messages to the Agent but never sends one.

The rest of the platform's markup is rewritten too, so no channel, group or role is
named and no id is left: channel links read "#a-channel", user groups "@a-group",
Discord roles "@a-role". Slack links keep their label (or the address), and Discord
custom emoji their name. Text people typed is not markup and is copied as written.
"""

import re
from collections import Counter
from collections.abc import Callable, Sequence

from api.domains.conversations.models import AgentChatMessage, MessageDirection

_MENTIONS = {
    "slack": re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>"),
    "discord": re.compile(r"<@!?(\d+)>"),
}

_OTHER_MARKUP: dict[str, list[tuple[re.Pattern[str], str]]] = {
    "slack": [
        (re.compile(r"<#[CG][A-Z0-9]+(?:\|[^>]*)?>"), "#a-channel"),
        (re.compile(r"<!subteam\^[A-Z0-9]+(?:\|[^>]*)?>"), "@a-group"),
        (re.compile(r"<!(here|channel|everyone)(?:\|[^>]*)?>"), r"@\1"),
        (re.compile(r"<(?:https?|mailto):[^|>]+\|([^>]+)>"), r"\1"),
        (re.compile(r"<mailto:([^|>]+)>"), r"\1"),
        (re.compile(r"<(https?:[^|>]+)>"), r"\1"),
    ],
    "discord": [
        (re.compile(r"<@&\d+>"), "@a-role"),
        (re.compile(r"<#\d+>"), "#a-channel"),
        (re.compile(r"<a?:(\w+):\d+>"), r":\1:"),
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

    def rewrite(text: str) -> str:
        text = pattern.sub(lambda match: f"@{agent_name}" if match.group(1) == agent_id else "@someone", text)
        for markup, replacement in other_markup:
            text = markup.sub(replacement, text)
        return text

    return rewrite
