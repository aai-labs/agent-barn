# Workflows created and runs started from chat wait for the Member's own confirmation

Status: Accepted
Date: 2026-12-02
Origin: [AF-504](https://aai-labs.atlassian.net/browse/AF-504)

An Agent names the conversation its [Chat Grant](../features/chat-grants.md) is for, so whoever can
steer it can borrow the authority of a Member who wrote last in another conversation
([ADR](2026-11-23-agents-act-for-their-chatting-member.md)), and the model alone decided whether the
person had agreed. Creating a workflow or starting a run from chat therefore only makes a
[Workflow Proposal](../features/agent-workflows.md#workflow-proposals). Agent Barn posts it into the
conversation it came from and does it only once the Member it was proposed for confirms it themselves:
signed in on the web (its Web Chat card or its page), or with a `confirm` reply in Slack that Agent Barn
reads from Slack, as [Slack decisions](2026-11-24-slack-decisions-are-read-from-the-members-reply.md)
are.

## Considered alternatives

- **Keep the confirmation to the model.** Simplest, but borrowed authority could still create
  workflows and start runs as another Member.
- **The Agent shares the proposal's link instead of Agent Barn posting it.** Whoever steers the
  Agent would then choose where the proposal appears, and the Member it names might never see it.
- **A typed reply confirms in Web Chat too.** The Web Chat viewer is already signed in, so a button
  that calls Agent Barn with their own session proves more than text the platform has to read.
- **Only the proposal's page, in Slack as well.** One mechanism, but Slack users would leave Slack
  for every run.

## Consequences

- Borrowed authority can still read workflows and runs, and can make a proposal, which the Member
  sees in their own conversation and can ignore or cancel. It cannot create or start anything.
- A proposal lapses after 30 minutes, the chat grant's message window, and a newer one in the same
  conversation replaces it, so a `confirm` reply always means one proposal.
- Confirming on the web needs a signed-in session: a Personal API key, which an Agent could be
  given, cannot confirm.
- A proposal that Agent Barn cannot post is withdrawn rather than left waiting unseen.

## Revisit when

Agents need to create or run workflows on their own, without a person in the conversation.
