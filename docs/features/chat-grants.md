# Chat grants

Why: [ADR](../adr/2026-11-23-agents-act-for-their-chatting-member.md). An Agent's own key never carries a person's authority. A **Chat Grant** lets the turn that
answers a Member's chat message act for that Member, and for nobody else. Features that let a
person drive platform work from chat, starting with [workflows from an Agent's chat](agent-workflows.md#workflows-from-an-agents-chat),
build on it.

## Issuing

The Agent asks for a grant with its ingest key:

`POST /ingest/v1/agents/{agent_id}/chat-grants` with either `{"session_key": "..."}` (Web Chat)
or `{"slack": {"channel_id", "user_id", "thread_ts"?}}` (Slack), never both.

### Only chosen people

Anyone who can talk to an Agent can steer it, and a steered Agent can ask for a grant naming
another conversation (see [Limits](#limits)). So no grant is issued, in any conversation, while
an enabled Connection of the Agent, of its Parent Agent or of their Bots (they share one runtime)
lets anyone talk to it. Each platform decides (`PlatformPlugin.admits_only_chosen_people`):

| Platform | Admits only chosen people when |
| --- | --- |
| Slack | channel access is Allowlist, and direct messages are Allowlist or Off. Bot access does not count (see [Limits](#limits)) |
| Microsoft Teams, Telegram | channel or group access is Allowlist, and direct messages are Allowlist or Off |
| WhatsApp | groups and direct messages are each Off or Allowlist |
| Discord | Allow all users is off |
| Email | Who may email this agent is Allowlist |
| Web Chat, Agent Barn Telegram | always: only Members, and Telegram users a Member linked, reach the Agent |

A platform without a rule counts as open. The 403 names the open platforms. A disabled or
retired Connection does not count.

### Web Chat

The session key is the runtime session the Communications adapter names for a conversation,
`[prefix]connection:{connection_id}:{location}:{thread}`; any prefix before `connection:` is
ignored. The rest is the conversation's ordering key.

A grant is issued only when all of these hold:

- the newest inbound message in that conversation was **claimed by this Agent's runtime** within
  the last 30 minutes (a message still waiting for the runtime grants nothing);
- the conversation is on **Web Chat**, whose sender is the platform User the conversation is
  named after (other platforms do not identify a platform User yet);
- that User is a Member of the Agent's Organization and still holds `agent.update` on the Agent.

### Slack

Agent Barn never receives Slack's events, so it checks the conversation with Slack itself, using
the Agent's Slack Connection bot token. A grant is issued only when all of these hold:

- the Connection's own rules allow the conversation: a DM (`D…`) needs that user on the Direct
  messages allowlist; a channel needs the channel listed;
- in Slack's history of the conversation (the thread when one is named) from the last 30
  minutes, the newest message a person wrote (no `bot_id`, no `subtype`) is that Slack user's.
  A later message by someone else moves the conversation on to them; the Agent's own replies
  do not. Each message's own timestamp is checked against the window, since Slack returns a
  thread's parent however old it is;
- the Slack user is a [Slack Link](slack-links.md)ed Member, or is linked now by a verified
  email match; otherwise the 403 tells the Agent to offer its `link` action;
- that Member still holds `agent.update` on the Agent.

Channel and user ids are compared uppercased, since some runtimes lowercase them. The grant's
origin is the Slack Connection and channel; its thread is the named thread, or in a channel the
message's own timestamp, so news of the work goes into the thread under it.

The response carries the grant, its expiry (15 minutes), the Member's name and `message_id`,
the message the grant rests on (a Web Chat delivery id or a Slack message's timestamp), so the
runtime can recognise a retried request for that message as the same request. Otherwise the
request is a 403; a wrong Agent key is a 401.

The runtime tool that asks (`agentbarn-workflow`) is given the session key, or the Slack channel,
user and thread, by its plugin; see
[Workflows from an Agent's chat](agent-workflows.md#workflows-from-an-agents-chat).

## Using

Agent-facing routes that act for a person depend on `chatting_member`
(`api/domains/chat_grants/contract.py`): the Agent's key in `Authorization` and the grant in
`X-Agentbarn-Chat-Grant`. Each use checks the grant's signature, expiry and Agent, then rebuilds the
Member from current state: the User must exist, their security stamp must match the one the grant
was issued with (a password change or session reset ends it), and they must still be a Member
holding `agent.update` on the Agent. The resulting `CurrentUserContext`:

- has credential class `CHAT_GRANT`, which platform administration routes refuse;
- holds only the Agent's Organization, never the Member's other Organizations;
- goes through the same services and Permission checks as the Member's own requests.

A grant is a signed token of its own type; `/api/v1` does not accept it as a sign-in token.
The route also yields the conversation (`ChatOrigin`), so work started from chat can report back
there, and the message the grant rests on (`message_id`: a Web Chat delivery id or a Slack
message's timestamp), so a route can read what that message said, as
[decisions in Slack](agent-workflows.md#decisions-in-slack) do.

## Limits

- The whole Agent remains the runtime trust boundary. A grant is not a per-session secret: any
  session of the Agent can ask for one for a conversation where a Member messaged it recently.
  The 30-minute message window and 15-minute grant lifetime bound how long a Member's message
  lends their authority.
- The Agent names the conversation, so whoever can steer any of its sessions can ask for a grant
  for another conversation where a Member wrote last in the last 30 minutes, and act as that
  Member with that Member's permissions. [Only chosen people](#only-chosen-people) keeps strangers
  out, but these people can still do it:
  - other Members who chat with the Agent in Web Chat;
  - everyone in an allowlisted Slack or Teams channel, or Telegram or WhatsApp group, including
    Slack guests and Slack Connect users in a shared channel, since those allowlists choose
    channels, not people;
  - a Slack bot that Bot access lets in, which under Open is any bot in a channel the Agent may use, and whoever can steer that bot;
  - everyone on a direct-message or sender allowlist, and in a Bot's conversations.

  Nothing ties a grant to the turn it answers. Creating a workflow or starting a run, though,
  only proposes it: it happens once the Member it names confirms it themselves, signed in or with
  their own Slack reply ([Workflow Proposals](agent-workflows.md#workflow-proposals),
  [ADR](../adr/2026-12-02-chat-changes-wait-for-the-members-confirmation.md)). What a borrowed
  grant can still do is read that Member's workflows and runs, and make a proposal, which Agent
  Barn posts into the Member's own conversation for them to ignore or cancel.
- Agent Barn Telegram is not covered yet: its messages reach the runtime through the bot's
  webhook rather than Communications deliveries. Slack and other channels have no platform User.
