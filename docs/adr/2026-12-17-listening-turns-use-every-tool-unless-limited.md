# Listening turns use every tool unless the Agent is limited

Status: Proposed
Date: 2026-12-17
Origin: the silent contributors epic, MDP-118 ([change log](../features/silent-contributors/CHANGELOG.md)), after a developer Agent listening in on Slack could not look up where a feature lives

A listen-in turn starts from a message that doesn't mention the Agent. Until now both runtimes limited those turns to posting and web search: OpenClaw to `message`, `web_search`, `web_fetch` and `x_search`, Hermes to `post_to_room`, `web_search` and `web_extract`. An Agent could correct a claim only from what it already knew or found on the web, not from the repository, tickets or APIs it was given. We reverse the default. A listening turn may use every tool, and is told to check facts but never change anything. An Organization Owner or Admin can limit an Agent to a list of tools; posting always works. Every existing Agent gets every tool at its next start.

## Considered alternatives

- **Keep the fixed list.** It blocks the use case that raised this: answering "where is this feature?" from the code.
- **Remove the limit entirely.** It leaves no way to restrict an Agent that listens in somewhere sensitive.
- **Limited by default, with an opt-in to every tool.** Rejected by maintainers: users won't change a detail like this, so the default has to be the useful one.

## Decisions confirmed on 2026-12-17

- Every tool by default, with an optional per-Agent list, as the maintainers agreed: "unless we know for sure, I don't see the reason for any limitation", "always assume a lazy user", and "make it unrestricted and an advanced user can limit the allowed tools".
- Existing Agents get every tool too, from their next start, rather than keeping the old list.
- Only Organization Owners and Admins set the list, through a new Organization Permission, `agent.listen_in.manage`. A Bot can't have one.
- Both runtimes. The listen-in prompt says to check facts but change nothing.
- Nothing on a listening turn waits for an approval nobody in the room can give. Hermes denies it, as for a scheduled job. OpenClaw never waits: with approval off its approvals plugin runs the command, and otherwise it runs only a command the decision model allows and refuses the rest.

## Consequences

- An unmentioned message can make the Agent run any tool it has, at the cost of one model turn as before. The prompt asks it not to change anything, but only a list enforces that.
- A Hermes listening turn still speaks only through `post_to_room`: Hermes' other ways to speak or ask stay blocked.
- Owners and Admins should review Agents with listen-in channels before release; the [change log](../features/silent-contributors/CHANGELOG.md) records that step.
