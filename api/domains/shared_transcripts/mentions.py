"""Platform mentions in shared messages.

Slack and Discord store a mention as markup holding the person's user id
(``<@U0BTM606Z1R>``, ``<@123456>``), Teams as their display name (``<at>Jane Doe</at>``),
WhatsApp as their phone number (``@14155551234``) and Telegram as their username
(``@jane_doe``). A Shared Transcript never publishes who wrote what, so each mention
becomes "@someone", or "@{Agent}" for the Agent's own. Other platforms (email, Web Chat)
have no mention markup.

The Agent's own platform id is not stored for runtime-owned Connections, so it is
inferred: the id that opens people's messages to the Agent but never sends one (on
Telegram, only a bot's username, since people's never end in "bot"; on WhatsApp a sender's
JID counts as their number). Teams keeps no mention of the Agent's own, so a Teams
mention is the Agent's only when it is the Agent's name. Telegram and
WhatsApp mentions are plain text, so an address like ``jane@example.com`` is left alone,
and Telegram's are left as written inside code, where ``@property`` is a decorator.

The rest of the platform's markup is rewritten too, so no channel, group or role is
named and no id is left: channel links read "#a-channel", user groups "@a-group",
Discord roles "@a-role". Links keep their label (or the address), except an address that
names a workspace, server, chat or person: a Slack workspace or file address, a Discord
message link, invite, attachment or profile, a Teams link, a ``wa.me`` or WhatsApp
group or chat link, a ``t.me``, ``tg://`` or Telegram Web link, in any case. Those
become "[Slack link]", "[Discord link]", "[Teams link]", "[WhatsApp link]" and
"[Telegram link]". Discord custom emoji keep their name and slash commands theirs.

Inside code (a fenced block or an inline span) text is meant literally, so only markup
that carries an id is rewritten there: a mention, channel, group, role, emoji, command,
workspace address or message link. Brackets around a link, ``<!here>`` and the like are
left as written.
"""

import re
from collections import Counter
from collections.abc import Callable, Sequence

from api.domains.conversations.models import AgentChatMessage, MessageDirection

_TELEGRAM_MENTION = re.compile(r"(?<![\w@.])@([A-Za-z]\w{4,31})")

_MENTIONS = {
    "slack": re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>"),
    "discord": re.compile(r"<@!?(\d+)>"),
    # Teams keeps a mention as the person's display name in <at> markup.
    "teams": re.compile(r"<at\b[^>]*>(.*?)</at>", re.DOTALL),
    # WhatsApp writes the phone number (or its linked id) after the @.
    "whatsapp": re.compile(r"(?<![\w@.])@(\+?\d{6,})"),
    "telegram": _TELEGRAM_MENTION,
    "agentbarn_telegram": _TELEGRAM_MENTION,
}

# A Telegram mention is plain text, as a decorator in code is: code keeps it as written.
_PLAIN_TEXT_MENTIONS = {"telegram", "agentbarn_telegram"}


def _may_be_agent(platform_key: str, mentioned: str) -> bool:
    # Every Telegram bot's username ends in "bot"; a person who opens messages is not the Agent.
    return not platform_key.endswith("telegram") or mentioned.lower().endswith("bot")


def _sender_ids(messages: Sequence[AgentChatMessage]) -> set[str]:
    """Every sender id, and its number when it is a WhatsApp JID (``14155551234@s.whatsapp.net``)."""
    ids = {message.sender_id for message in messages if message.sender_id}
    return ids | {re.sub(r"\D", "", sender.split("@")[0]) for sender in ids}


_CODE = re.compile(r"(```[\s\S]*?(?:```|$)|`[^`\n]*`)")


def _address(start: str) -> re.Pattern[str]:
    """An address beginning with ``start``, up to whitespace, markup or a backtick, less
    trailing punctuation. Hosts and schemes ignore case, and the address must not continue
    another word or host (``best-t.me`` is another site)."""
    return re.compile(rf"(?<![\w.-]){start}(?:[^\s<>|`]*[^\s<>|`*.,;:!?'\")\]])?", re.IGNORECASE)


# Each names a workspace, server, chat, group or person, by name, id or phone number.
_SLACK_ADDRESS = _address(r"https?://(?:[\w-]+\.)*slack(?:-files|-gov)?\.com\b")
_DISCORD_ADDRESS = _address(
    r"https?://(?:(?:[\w-]+\.)?discord(?:app)?\.com/(?:channels|invite|users)/|discord\.gg/"
    r"|(?:cdn\.discordapp\.com|media\.discordapp\.net)/)"
)
_TELEGRAM_ADDRESS = _address(r"(?:(?:https?://)?(?:t|telegram)\.me/|tg://|https?://web\.telegram\.org/)")
_WHATSAPP_ADDRESS = _address(
    r"(?:(?:https?://)?wa\.me/|https?://(?:api|web)\.whatsapp\.com/send|https?://chat\.whatsapp\.com/|whatsapp://)"
)
_TEAMS_ADDRESS = _address(r"https?://teams\.(?:(?:microsoft|live)\.com|cloud\.microsoft)/")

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
        (_SLACK_ADDRESS, "[Slack link]", True),
    ],
    "discord": [
        (re.compile(r"<@&\d+>"), "@a-role", True),
        (re.compile(r"<#\d+>"), "#a-channel", True),
        (re.compile(r"<a?:(\w+):\d+>"), r":\1:", True),
        (re.compile(r"</([\w -]+):\d+>"), r"/\1", True),
        (re.compile(r"<sound:\d+:\d+>"), "[sound]", True),
        (re.compile(r"<(https?:[^>]+)>"), r"\1", False),
        # A message link, invite or attachment names the server or channel.
        (_DISCORD_ADDRESS, "[Discord link]", True),
    ],
    "teams": [(_TEAMS_ADDRESS, "[Teams link]", True)],
    "whatsapp": [(_WHATSAPP_ADDRESS, "[WhatsApp link]", True)],
    "telegram": [(_TELEGRAM_ADDRESS, "[Telegram link]", True)],
    "agentbarn_telegram": [(_TELEGRAM_ADDRESS, "[Telegram link]", True)],
}


def mention_rewriter(platform_key: str, messages: Sequence[AgentChatMessage], agent_name: str) -> Callable[[str], str]:
    """A function that rewrites ``platform_key``'s mentions in a message's text, with the
    Agent's own id inferred from ``messages`` (the whole location, not just a range)."""
    pattern = _MENTIONS.get(platform_key)
    if pattern is None:
        return lambda text: text
    other_markup = _OTHER_MARKUP.get(platform_key, [])
    senders = _sender_ids(messages)
    openers = Counter(
        match.group(1)
        for message in messages
        if message.direction == MessageDirection.INBOUND
        and (match := pattern.match(message.content.lstrip())) is not None
        and match.group(1).lstrip("+") not in senders
        and _may_be_agent(platform_key, match.group(1))
    )
    agent_id = openers.most_common(1)[0][0] if openers else None

    def is_agent(mentioned: str) -> bool:
        # A Teams mention is a display name: the Agent's is its name.
        if platform_key == "teams":
            return " ".join(mentioned.split()).casefold() == agent_name.casefold()
        return mentioned == agent_id

    def rewrite_part(text: str, in_code: bool) -> str:
        if not (in_code and platform_key in _PLAIN_TEXT_MENTIONS):
            text = pattern.sub(lambda match: f"@{agent_name}" if is_agent(match.group(1)) else "@someone", text)
        for markup, replacement, carries_id in other_markup:
            if carries_id or not in_code:
                text = markup.sub(replacement, text)
        return text

    def rewrite(text: str) -> str:
        parts = _CODE.split(text)
        # split() with one group alternates text and code: odd indexes are code.
        return "".join(rewrite_part(part, in_code=index % 2 == 1) for index, part in enumerate(parts))

    return rewrite
