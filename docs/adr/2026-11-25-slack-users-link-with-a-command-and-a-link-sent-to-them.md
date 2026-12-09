# Slack users link with a command, and Agent Barn sends the link to them

Status: Superseded in part by [Slack users link by asking the Agent](2026-12-09-slack-users-link-by-asking-the-agent.md): Slack apps declare no `/agentbarn` and the runtimes no longer answer it; the link sent to the Slack user stands.
Date: 2026-11-25
Origin: [AF-470](https://aai-labs.atlassian.net/browse/AF-470)

A Slack user who is not linked by email links from Slack itself: they type `/agentbarn link` to
any of the Organization's Agents, and Agent Barn sends a one-time link into that Slack user's own
direct messages with the Agent's app. Whoever opens it signed in is linked to that Slack user
([Slack Links](../features/slack-links.md)). This replaces the code a Member got in Agent Barn and
sent to an Agent in a direct message.

## Considered alternatives

- **The command takes a code from Agent Barn** (`/agentbarn link K7QM-3XPA`). A slash command
  leaves no message Agent Barn can read back from Slack, so it would have to trust the pod to say
  who typed the code: a compromised pod that saw a code could link any Slack user to that Member.
- **A code sent as a direct message**, which Agent Barn reads back from Slack to learn its author.
  Safe, but it means copying a code from Agent Barn into Slack, and a code typed into a chat can
  still reach the model if a runtime misses it.

## Consequences

- Only the Slack user's identity comes from the pod, and it is only used as the address: the link
  reaches nobody else. The Member comes from the signed-in session that opens it.
- The link carries the Member's authority, so it is short-lived, works once, is stored as a hash,
  rides in the URL fragment and tells the person not to share it.
- Every Agent's Slack app declares `/agentbarn` and the `commands` scope; apps created from an
  older manifest add them and reinstall before the command works there.
