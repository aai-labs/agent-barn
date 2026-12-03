# Platform Administrators take providers away, and Agents on them stop

Status: Accepted
Date: 2026-12-03
Origin: AF-515

A Platform Administrator may narrow an LLM Provider Connection's Provider Access, remove one of its models, delete it, or save a platform default model, whatever Organizations use it, and each running Agent or Bot that can then no longer run its model is stopped with the reason. The reason, as decided: "Platform Administrators decide which LLM providers and models each Organization may use. An Agent on a provider or model taken away can no longer be served, so it is stopped with the reason, rather than left failing every call or moved to a model nobody chose." This is a further platform write on Organization-owned resources, which [Platform Administrators set one Agent's size](2026-10-22-platform-administrators-set-an-agents-size.md) says needs its own decision.

## Consequences

- The four saves (`PUT /platform/settings/llm-providers/{slug}/organizations`, `PUT .../{slug}/models`, `DELETE .../{slug}` and `PUT /platform/settings/default-model`) are no longer refused for use. After each, the API process stops the Agents and Bots cut off, through FastAPI `BackgroundTasks`, as managed updates run.
- An Agent or Bot is cut off when its running model, or the model it would start on, its own or its default, is on a connection that is gone, closed to its Organization, or no longer stores it. The stop goes through the Agent's normal lifecycle: its lock, and the managed-update and restore-point guards, which leave a busy Agent to a later pass. It ends in `ERROR` with `MODEL_UNAVAILABLE`, recorded by the ordinary `agent.stopped` Event with the administrator as actor, so its creator and Agent Owners get the usual email.
- A Parent Agent whose Bots alone are cut off restarts without them; the Bots end in `ERROR`.
- No Agent is moved to another model, and the Organization's allowlist entries, own default and Agents' models are kept. Opening the connection again, and storing a removed model again, makes them valid; stopped Agents stay stopped until someone starts them.
- A stop-only sweep in the 15-minute LLM budget reconciliation stops any Agent a save missed; the CronJob lacks the Agent image settings, so it stops but never starts.
- Decisions, Agent Memory and Playbook extraction are not affected: they follow each connection's platform features switch, not its Provider Access.
