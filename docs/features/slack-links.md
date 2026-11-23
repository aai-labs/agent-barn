# Slack Links

Why: [ADR](../adr/2026-11-23-slack-users-are-linked-to-members-per-workspace.md). A **Slack Link**
says which Member of an Organization a Slack user is, in one Slack workspace. It lets an Agent in
Slack act for that person, the way a [chat grant](chat-grants.md) lets an Agent in Web Chat act
for the signed-in Member.

## What a link covers

One link covers every Agent of the Organization whose Slack app is installed in that workspace.
A Slack user has at most one active link per Organization and workspace, and a Member has at
most one Slack user there; linking again ends the earlier link. Removing the Membership removes
its links. Links are stored in `slack_link` (Organization, Slack team id and name, Slack user id
and name, Membership, method `EMAIL` or `CODE`, `unlinked_at`).

Agent Barn never receives Slack's events: each Agent's Slack app runs in Socket Mode in its pod,
and everything the pod reports comes through the Agent's own key. So every fact a link rests on
is read from Slack directly, with the Slack Connection's own bot token. The workspace is the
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

## Linking with a code

A Member who is not matched (or wants another Slack user) links with a code:

1. On their Account page, under Slack, the Member asks for a code:
   `POST /api/v1/organizations/{organization_id}/slack-links/codes` returns a code such as
   `K7QM-3XPA`, valid for 10 minutes. Only its SHA-256 hash is stored (`slack_link_code`), and a
   new code makes the Member's earlier unused one stop working.
2. They send the code in a direct message to any of the Organization's Agents in Slack.
3. The Agent's runtime reports the message by channel and timestamp only:
   `POST /ingest/v1/agents/{agent_id}/slack-links` with `{channel_id, message_ts, thread_ts?}`,
   authenticated by the Agent's ingest key.
4. Agent Barn fetches that message from Slack. It must be a person's own message (no `bot_id`,
   no `subtype`) and hold an unexpired, unused code of the Agent's Organization; the code is
   spent and the message's author is linked to the code's Member. The response says what to
   tell the person (`linked`, `message`).

## Link codes in Slack

The runtimes catch a link code before the model sees it. A Slack direct message whose whole text
is a code (`K7QM-3XPA`, optionally after `link`) is dropped from dispatch; the plugin runs
`agentbarn-workflow link-slack` with the message's channel and timestamp and replies in the DM
with what Agent Barn answered. Codes sent in channels are not caught.

## Managing links

`GET /api/v1/organizations/{organization_id}/slack-links` lists the signed-in Member's own
active links, and `DELETE …/slack-links/{link_id}` ends one of them (404 for anyone else's). Both
need Membership of the Organization; another Organization is 403. Ending a link also stops the
[news of workflow runs](agent-workflows.md#workflows-from-an-agents-chat) the Member started in
that workspace.
