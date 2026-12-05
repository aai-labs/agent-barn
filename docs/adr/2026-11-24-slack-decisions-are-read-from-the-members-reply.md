# Slack decisions are read from the Member's own reply, not taken from buttons

Status: Accepted
Date: 2026-11-24
Origin: [AF-470](https://aai-labs.atlassian.net/browse/AF-470)

Workflows are managed from Slack, so a linked Member should be able to decide at a run's
Approval step there. Agents act for the Member they are chatting with
([ADR](2026-11-23-agents-act-for-their-chatting-member.md)), but they never decide on their own.
Each Agent's Slack app runs in Socket Mode in its pod, so Slack sends a button click only to the
pod, never to Agent Barn, and Agent Barn cannot ask Slack who clicked or which button. A Member
therefore decides by replying to the run's news in Slack (`approve`, `changes <what to fix>`,
`reject <why>`). The Agent passes on what it understood, and Agent Barn decides only after reading
that reply from Slack with the Connection's bot token
([Decisions in Slack](../features/agent-workflows.md#decisions-in-slack)).

## Considered alternatives

- **Interactive buttons, trusting the pod's report of the click.** The usual Slack experience, and
  both runtimes let plugins handle clicks. But Agent Barn could not check the report, so whatever
  holds the Agent's key, including the Agent itself, could approve as any linked Member.
- **Link buttons that open the run page with a decision chosen.** Safe, but the decision still
  happens on the web.
- **Reactions on the news message.** Slack does report who reacted, but a reaction carries no
  note, so it cannot request changes or say why a run was rejected.

## Consequences

- A decision rests on a message Slack says the linked Member wrote in the run's own conversation,
  after the step started waiting, and whose first words say that decision. The Agent can only
  choose which run and decision to pass on, and Agent Barn refuses any that the reply does not say.
- A reply does not name its run, so it decides nothing when several runs wait in that conversation.
- The news message keeps an "Open run page" button and states which replies decide.
- Commands waiting for approval, and every Web Chat decision, stay on the run page.
