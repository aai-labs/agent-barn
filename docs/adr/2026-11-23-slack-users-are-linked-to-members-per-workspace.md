# Slack users are linked to Members per workspace, by email or by code

Status: Superseded in part by [Slack users link with a command, and Agent Barn sends the link to them](2026-11-25-slack-users-link-with-a-command-and-a-link-sent-to-them.md)
Date: 2026-11-23
Origin: [AF-470](https://aai-labs.atlassian.net/browse/AF-470)

Slack is the channel people mainly use, and workflows need to be managed from there. Agents act
for the Member they are chatting with ([ADR](2026-11-23-agents-act-for-their-chatting-member.md)),
so a Slack user must be known as a Member. A [Slack Link](../features/slack-links.md) ties a Slack
user to one Membership for one Slack workspace and covers every Agent of the Organization in that
workspace. A Slack user whose Slack email is a Member's verified email is linked automatically;
anyone else links by sending a one-time code from Agent Barn to an Agent in Slack.

## Considered alternatives

- **Code only.** Explicit, but a manual step for everyone. Rejected in favour of linking matching
  emails automatically, keeping the code for everyone else.
- **Email only.** Leaves out people whose Slack email differs or is hidden.
- **Sign in with Slack (OpenID Connect).** The strongest identity, but each Agent brings its own
  Slack app with no redirect URL or client secret configured.
- **One link per Agent.** People use several Agents in the same workspace; linking each would
  repeat the same step.

## Consequences

- Agent Barn never receives Slack's events, so link evidence is read from Slack with the
  Connection's own bot token instead of trusted from the Agent: a code is only spent from a
  message Slack says that user wrote, and an email match uses the profile Slack returns.
- An email match trusts the workspace's emails. Guests, other workspaces' users (Slack Connect),
  bots and deactivated users are never matched; they link with a code.
- The workspace is learned from Slack (`auth.test`) and kept on the Connection.
