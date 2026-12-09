# Slack Links

Why: [ADR](../adr/2026-11-23-slack-users-are-linked-to-members-per-workspace.md), and for linking from Slack [this ADR](../adr/2026-11-25-slack-users-link-with-a-command-and-a-link-sent-to-them.md). A **Slack Link**
says which Member of an Organization a Slack user is, in one Slack workspace. It lets an Agent in
Slack act for that person, the way a [chat grant](chat-grants.md) lets an Agent in Web Chat act
for the signed-in Member.

Status: in place, including linking by asking an Agent in both runtimes
([change log](agent-workflows/CHANGELOG.md)).

## What a link covers

One link covers every Agent of the Organization whose Slack app is installed in that workspace.
A Slack user has at most one active link per Organization and workspace, and a Member has at
most one Slack user there; linking again ends the earlier link. Removing the Membership removes
its links. Links are stored in `slack_link` (Organization, Slack team id and name, Slack user id
and name, Membership, method `EMAIL` or `COMMAND`, `unlinked_at`).

Agent Barn never receives Slack's events: each Agent's Slack app runs in Socket Mode in its pod,
and everything the pod reports comes through the Agent's own key. So a link never rests on what
the pod says alone: Agent Barn talks to Slack directly, with the Slack Connection's own bot token,
reading a profile to match an email and sending a link only to the Slack user it is for. The workspace is the
Connection's `external_workspace_id`, Slack's team id from `auth.test`: it is learned the first
time a link needs it and cleared whenever the Connection's credentials change, since new tokens
may belong to another workspace.

## Linking by email

When an Agent needs to know who a Slack user is and they have no link, Agent Barn reads their
profile with `users.info`. It links them when the profile email, compared without case, is the
verified email of exactly one Member of the Agent's Organization. It never links by email:

- guests (`is_restricted`, `is_ultra_restricted`);
- users of another workspace, such as Slack Connect members (`team_id` differs);
- bots and deactivated users;
- anyone when the app lacks `users:read.email` and Slack returns no email.

A matched user is linked from then on, so later requests don't read the profile again.

## Linking from Slack

A Slack user who is not matched (or a Member who wants another Slack user) links from Slack
([ADR](../adr/2026-12-09-slack-users-link-by-asking-the-agent.md)):

1. In any conversation with one of the Organization's Agents in Slack, they ask it to link their
   Slack account. The Agent calls its `agentbarn_workflow` tool with `link`, which runs
   `agentbarn-workflow link-slack` with the Slack channel, thread and person the turn answers,
   taken from the runtime, never from the model:
   `POST /ingest/v1/agents/{agent_id}/slack-links/asks` with `{channel_id, user_id, thread_ts?}`,
   authenticated by the Agent's ingest key. Agent Barn reads the conversation from Slack, as
   [chat grants](chat-grants.md) do, and goes on only when the newest message a person wrote there
   in the last 30 minutes is that user's, in a conversation the Connection's DM and channel rules
   allow; otherwise nothing is sent and the answer says so. A turn answering a thread someone else
   started, for example, sends nothing.
2. Agent Barn reads that Slack user with `users.info` (bots, apps and deactivated users get no
   link) and keeps a one-time link for them, valid for 10 minutes, in `slack_link_request`
   (Organization, Slack team and user ids and names, and only the SHA-256 hash of the link's
   secret). A new link makes the Slack user's earlier unused one stop working.
3. Agent Barn itself opens the Slack user's direct messages with the Agent's app
   (`conversations.open`) and sends the link there, so only that Slack user gets it, whoever the
   runtime named. The answer, which the Agent passes on, says to look there, or why nothing was
   sent.
4. The link opens `/dashboard/{organization_id}/slack-link#<secret>`. The secret is in the
   fragment, which browsers never send to a server, and the page clears it from the address
   bar once read. The page shows which Slack user in which workspace would be linked
   (`POST …/slack-links/requests/lookup` with `{token}`), and links them to the signed-in Member
   when they confirm (`POST …/slack-links` with `{token}`). Both need Membership of the
   Organization; a used, replaced or expired link is 404 and says to ask again.
   Signing in always lands on the dashboard, so someone who was signed out opens the link from
   Slack again afterwards.

Whoever opens the link while signed in becomes that Slack user for the Organization's Agents in
that workspace, so the message says not to share it. A link made this way or with the command is
stored with method `COMMAND` and shown as "Linked from Slack".

## `/agentbarn link` in older Slack apps

Slack apps made from a manifest before 2026-12-09 declare `/agentbarn`; new manifests declare no
slash command, because Slack gives a command to only one app per workspace and each Agent's app
would take it from the last one installed. Both runtimes still answer it: their
`agentbarn-workflows` plugin adds `/agentbarn` when the pod runs the Slack app itself (native
Slack), and answers it before any model sees it, in a reply only the person sees.
`/agentbarn link` runs `agentbarn-workflow link-slack --user=<slack user id>`, which asks
`POST /ingest/v1/agents/{agent_id}/slack-links/requests` with `{user_id}`, and steps 2 to 4 follow;
anything else explains the command. Hermes calls plugin commands with their arguments only, so its
`pre_gateway_dispatch` hook keeps the Slack sender of the event for the command in the same
dispatch. OpenClaw passes the sender to the command and runs it as the Bot whose Slack app
received it. A workspace admin can remove the command from older apps to stop them taking it
from one another; asking the Agent keeps working without it.

## Managing links

`GET /api/v1/organizations/{organization_id}/slack-links` lists the signed-in Member's own
active links, and `DELETE …/slack-links/{link_id}` ends one of them (404 for anyone else's). Both
need Membership of the Organization; another Organization is 403. Ending a link also stops the
[news of workflow runs](agent-workflows.md#workflows-from-an-agents-chat) the Member started in
that workspace, and the [approval requests](agent-workflows.md#send-approval-requests) sent to
them as a run's initiator.
