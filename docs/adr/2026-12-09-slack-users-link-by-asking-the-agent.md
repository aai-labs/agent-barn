# Slack users link by asking the Agent, not with a shared slash command

Status: Accepted
Date: 2026-12-09
Supersedes in part: [Slack users link with a command](2026-11-25-slack-users-link-with-a-command-and-a-link-sent-to-them.md)

A Slack user who is not linked by email asks one of the Organization's Agents in Slack to link
their account. The Agent's `agentbarn_workflow` tool passes on the conversation and person its
turn answers, Agent Barn checks with Slack that this person wrote the newest message there, and
sends the same one-time link into their direct messages. Slack app manifests no longer declare
`/agentbarn`, and the runtimes no longer answer it. The reason is that Slack lets only one app in a
workspace own a slash command: every Agent's app declared `/agentbarn`, so each new install took the command from the last one (Slack
tells the people who used it), and `/agentbarn link` went to whichever Agent installed last, which
can belong to another Organization or Agent Barn instance.

## Considered alternatives

- **A slash command per Agent** (`/<bot-name>`). Ends the collision, but every existing app has to
  change its command and reinstall, and two Agents with the same name still collide.
- **Keep `/agentbarn` and document the collision.** Linking keeps going to the last-installed app.

## Consequences

- No reinstall: the ask uses only scopes the manifest has had since 2026-09-01 (`users:read`,
  `im:write`, `chat:write` and the `*:history` scopes chat grants already read).
- The link still reaches only the Slack user the runtime names, and only after Slack shows that
  person asked there, so a turn answering a thread someone else started sends nothing.
- Linking depends on the model calling the tool; its answer says what was sent.
- The command is removed outright rather than kept for apps made from an older manifest: kept,
  it went on colliding and people got Slack's errors. Those apps still declare `/agentbarn`, which
  nothing answers, until a workspace admin removes it from them.
