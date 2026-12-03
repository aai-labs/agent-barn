# Agents act for the Member they are chatting with

Status: Accepted
Date: 2026-11-23
Origin: [AF-470](https://aai-labs.atlassian.net/browse/AF-470)

When a person asks an Agent in chat to manage workflows (create one, start a run, report on it), the Agent acts with that Member's authority through a short-lived [Chat Grant](../features/chat-grants.md), rechecked against their current Membership and `agent.update` on every call, rather than with authority of its own. We need to track who ran and who edited a workflow, and that record must name the Member who asked, not the Agent.

## Considered alternatives

- **The Agent acts in its own name.** Anyone who can message the Agent could create and run workflows, and runs and versions would be attributed to the Agent rather than a person. Rejected for now; it may be allowed later, for example for Agents that manage workflows on their own.
- **The platform pushes a grant to the runtime with each message.** Neither runtime hands per-message data to plugins, Agent Barn Telegram bypasses Communications deliveries, and Hermes's unsandboxed terminal could read a pushed grant anyway. The Agent instead asks for a grant for the conversation it is in, and the platform decides from its own delivery records whom it may act for.

## Consequences

- Workflows created and runs started from chat record the chatting Member as creator and initiator, exactly as when they act on the web.
- Only conversations whose sender is a known platform User can carry authority: Web Chat, Slack through [Slack Links](../features/slack-links.md), and Agent Barn Telegram once its deliveries are recorded. Other channels cannot until their users are linked to Members.
- The whole Agent stays the runtime trust boundary: any of its sessions can ask for a grant for a conversation a Member wrote in recently. Time limits, not sessions, bound that authority.
- Because the Agent names the conversation, whoever can steer one of its sessions can borrow the authority of a Member who wrote last in another conversation. A grant goes only to the person who wrote the newest message there, and only while every Connection of the Agent's runtime admits chosen people alone, which keeps strangers out. The risk remains among everyone those Connections admit: other Members in Web Chat, and everyone in an allowlisted channel or group, including Slack guests and Slack Connect users, since channel allowlists choose channels, not people. Creating a workflow or starting a run waits for the Member's own confirmation ([ADR](2026-12-02-chat-changes-wait-for-the-members-confirmation.md)), so that borrowed authority reaches reads and proposals only.

## Revisit when

Agents need to manage workflows without a person in the conversation, or attribution to the Agent becomes acceptable for some actions.
