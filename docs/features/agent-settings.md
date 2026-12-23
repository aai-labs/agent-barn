# Agent Settings

## Read when

Read before changing the Organization-scoped default runtime model, the relationship between an Agent's model and its Organization's default, the model allowlist invariant, or the surface where owners manage Agent defaults.

## Role in the system

Agent Settings holds Organization-scoped defaults that Agents follow unless they override them. Runtime model is the first and currently only setting. The domain exists so that a default can be changed once and take effect across every Agent that inherits it, instead of being copied into each Agent at creation time where it can never be moved again.

An Agent Setting is resolved, never snapshotted. That single decision is what the rest of this document describes.

## Invariants

- One `organization_agent_settings` row per Organization, created lazily on first write. A missing row and an all-NULL row mean the same thing, so an Organization that has never opened Agent Settings needs no row.
- Every setting column is nullable, and NULL means "follow the platform value". `default_model IS NULL` resolves to the platform default model ([below](#platform-default-model)), so an Organization that never picks a default follows platform model upgrades rather than freezing whatever was configured on the day it was created.
- An Agent's `model` column keeps the empty string as its inherit sentinel. The column is non-nullable; clearing an override writes `""`, never NULL.
- Model resolution is two indirections deep and both are read at Agent start:
  - `effective_model(agent) = agent.model or effective_default_model(org)`
  - `effective_default_model(org) = org_settings.default_model or platform_default_model()`
  - `platform_default_model() = platform_agent_settings.model or Config.agent_default_model`
- An `allowed_models` entry names its LLM Provider Connection: `<connection slug>/<model>`, matched case-insensitively against a stored model with its `litellm/` prefix removed, so `openrouter/z-ai/glm-5.2` allows `litellm/openrouter/z-ai/glm-5.2`. Entries were bare OpenRouter ids until migration `e5c2a9d4b7f1`, which prefixed every stored entry with `openrouter/`. A save strips a `litellm/` prefix from incoming entries. A save checks its new entries, those no stored entry matches, globs included: each one's connection must be live and open to the Organization, and an entry off OpenRouter must name exactly a model stored on that connection. Entries the save keeps are not checked, so an Organization whose provider was taken away can still save its allowlist ([LLM providers](llm-providers.md#provider-access)). Globs are OpenRouter-only, and each new `openrouter/` entry must match a model in OpenRouter's catalogue when the catalogue can be read; `openrouter/` entries already stored are kept. The save checks without a lock and again in its own transaction under each named connection's lock taken shared; the refusals are in [the change log](llm-providers/CHANGELOG.md) (AF-484, PR 6). A new Organization starts with the platform default model's entry, without `litellm/`, while that model's connection is live, open to Organizations not created yet and, off OpenRouter, stores the model; otherwise its allowlist starts empty.
- An Organization's **own** default must be a member of its `allowed_models`. This is enforced at both ends: setting a default validates it against the allowlist, and editing the allowlist rejects a list that no longer permits the current default. An Agent that inherits therefore never runs a model its Organization disallows.
- A candidate default's connection must be live and open to the Organization, and a default off OpenRouter must be a model stored on that connection, matched exactly; the save checks this without a lock and again in its own transaction under the connection's lock taken shared. An OpenRouter candidate is additionally checked against the live OpenRouter catalogue, because OpenRouter's entries may be globs and an Organization on `["openrouter/*"]` would otherwise accept any string. That check is advisory: an unreachable catalogue logs and proceeds, matching how the allowlist editor already degrades.
- A hire, a Bot's included, makes the same connection check for the model the Agent will run: its own model, or the resolved default when it inherits. So an Organization without OpenRouter can't hire an Agent that inherits an OpenRouter default.
- The allowlist invariant cannot be stated about an Organization that follows the platform default. That value changes when a Platform Administrator saves one, which checks no Organization's Provider Access or allowlist, or on a deploy that changes `AGENT_DEFAULT_MODEL` while none is saved, with no request to this API in which to validate or repair anything. An inheriting Agent of such an Organization therefore starts on the platform default whatever the allowlist says; the start-time allowlist re-check applies only to Agents carrying an explicit override. Every start still checks that the model's LLM Provider Connection is open to the Organization ([LLM providers](llm-providers.md)).
- Reading and writing Agent Settings requires the Organization Permission `organization.update` — fixed Owner and Admin roles. An Organization Member is refused with 403.
- Changing a default emits `organization.agent_settings.changed` through the Domain Events outbox to the security-audit projection. Saving an unchanged value emits nothing.
- Changing a default never restarts an Agent. A running Agent keeps serving the model baked into its ConfigMap at start and picks the new default up on its next start, consistent with the rest of the Agent configuration surface where restarts stay explicit. The one exception is a platform default the Agent's Organization can't use: a running Agent inheriting it is stopped, not restarted ([LLM providers](llm-providers.md#provider-access)).
- Because of that, an Agent has two distinct model facts and a surface must not confuse them: `effective_model` is what it *would* start on now, while `running_model` records what its pod actually started on. `start_agent` writes the latter and `stop_agent` clears it; `pending_model` is set only when the two disagree, which is what lets a running Agent be shown as still serving the old model. The Agent detail page shows that state as a banner naming both models, alongside any other [pending restart reasons](agents.md). Team cards do not show it. Nothing recomputes this from Kubernetes — the runtime merges its config once at container start and never re-reads it.
- Agent counts exposed alongside the setting cover every non-deleted Agent in the Organization, not only those visible to the caller. They state how far a change reaches; they do not name Agents.

The Organization settings **Models** tab presents the default and allowed models. Enabled models appear in a searchable card grid; owners and admins add models through a searchable catalog dialog and save the resulting draft. The catalog includes context length and input/output prices when available; prices are displayed per million tokens. The catalog dialog and the default picker group models by LLM Provider Connection, OpenRouter first and the rest by name, and an enabled model of another connection shows that connection's slug as its provider with its stored prices. Provider logos are from [Simple Icons](https://simpleicons.org/) (CC0) and [Lobe Icons](https://github.com/lobehub/lobe-icons) (MIT); unknown providers use initials.

## Primary flows

### Read

`GET /organizations/{organization_id}/agent-settings` returns the Organization's own choice, the resolved effective value, which of the two it came from, and the split of Agents that inherit versus override. The resolved value is what lets a client show "Use organization default — GLM 5.2" without a second request.

### Change

`PUT /organizations/{organization_id}/agent-settings` sets or clears `default_model`. An explicit `null` reverts to following the platform default, and is refused with `400` while the platform default's LLM Provider Connection isn't open to the Organization ([LLM providers](llm-providers.md)); omitting the field leaves the stored value alone, which is what keeps the DTO usable once further settings live beside this one. Persisting the value and staging its Event share one session and one commit, so a settings change is never visible without its audit record.

### Effect on Agents

Nothing is written to any Agent. The next `start_agent` for an inheriting Agent resolves the new default and renders it into the runtime configuration. Agents with an explicit `model` are untouched at every step.

### Idle autostop

`idle_autostop_enabled` and `idle_autostop_days` (1 to 90, whole days because the sweep runs daily) choose whether the [idle autostop](agents.md#idle-autostop) sweep stops the Organization's running Agents nobody uses, and after how many days. Each is nullable and NULL follows the platform's, which Platform Administrators set (until they do, `AGENT_IDLE_AUTOSTOP_ENABLED` / `AGENT_IDLE_AUTOSTOP_DAYS`, default on, 7 days). While the platform has it on, its days are a ceiling: a save turning it off, or choosing more days, is refused with 400, and a longer window saved earlier is held to the platform's when read ([how the two combine](agents.md#idle-autostop)). Reads add `effective_idle_autostop_enabled` and `effective_idle_autostop_days`, what the next sweep applies, and `platform_idle_autostop_enabled` and `platform_idle_autostop_days`, the platform's. A save needs `organization.update` like every Agent Setting, emits `organization.agent_settings.changed` per changed setting with `inheriting_agent_count` set to every Agent of the Organization, and stops or starts nothing itself. Organization settings → **Idle Agents** shows and edits it.

### Platform default model

The platform default model is the model an Organization without its own default follows. It is one `platform_agent_settings` row (`id` 1, `model`, `updated_at`, `updated_by`); with no row it is `AGENT_DEFAULT_MODEL`. Once a row is saved, `AGENT_DEFAULT_MODEL` is no longer read, and there is no way back to it: a deploy that changes the variable changes nothing. Saving the model the variable names while no row exists still saves a row and records the event, pinning that model. The routes are under `require_platform_admin`:

- `GET /platform/settings/default-model` answers `{model, updated_at}`, `updated_at` null while no row is saved.
- `GET /platform/settings/default-model/models` lists the platform pool, `{value, label, connection}`: every live LLM Provider Connection with a key, whichever Organizations it is open to, OpenRouter's catalogue first unless it can't be read, then the others' stored models ([LLM providers](llm-providers.md#provider-access)).
- `PUT /platform/settings/default-model` with `{model}` saves one model of the pool and answers as `GET` does; it reads OpenRouter's catalogue only for an OpenRouter model. It is refused with `503` "The model catalog is unavailable." for an OpenRouter model while the catalogue can't be read, and `422` "Choose one of the listed models." for any other model outside the pool. In its transaction it takes the platform default lock exclusive, then the model's connection lock shared, and is refused with `409` when the model is no longer stored there. Which Organizations can use the connection doesn't matter: one following the default that can't use it can't hire or start Agents inheriting it until it can. Saving the current model records nothing; a change records `platform.default_model.changed` ([domain events](domain-events.md)).

Every write that can put an Agent on the platform default takes the platform default lock shared in its transaction, before any connection lock. A hire that inherits, a Bot's included, and a model change to inherit take it before reading either default, even while the Organization has its own default; an Organization clearing its own default takes it before reading the platform default. A platform default save therefore waits for such a write. A save never restarts an Agent; inheriting Agents pick it up at their next start. A running Agent inheriting a default its Organization can't use is stopped after the save ([LLM providers](llm-providers.md#provider-access)).

Platform Settings → **Organizations** shows it in a "Default model" card under Organization settings: the model, "Set by" "This deployment" while no row is saved and "A Platform Administrator" once one is, "Applies to" "Organizations without their own default" and "Changes reach Agents" "At their next start". Edit opens the pool grouped by connection; a refused save shows the API's message.

## Boundaries

Agent Settings owns the stored defaults and their validation. Agents own `Agent.model`, the resolution call at start, and the inherit/override contract on the Agent read model. Organizations own `allowed_models` and enforce the invariant on the allowlist side. `AgentSettingsLookupService` is the read-only seam other domains use, so neither Agents nor Organizations depends on `AgentSettingsService`.

The platform default model is the third fallback behind `resolve_default_model`, read by `AgentSettingsLookupService.platform_default_model()`, not a new resolution path.

## Source map

| Concern                                   | Authoritative source                                        |
| ----------------------------------------- | ----------------------------------------------------------- |
| Persistence and request/read contracts    | `../../api/domains/agent_settings/models.py`                |
| Validation, authority, and Event emission | `../../api/domains/agent_settings/service.py`               |
| Transaction boundary and outbox staging   | `../../api/domains/agent_settings/repository.py`             |
| Cross-domain resolution seam              | `../../api/domains/agent_settings/lookup.py`                 |
| HTTP routes                               | `../../api/domains/agent_settings/routes.py`                 |
| Platform default model                    | `../../api/domains/agent_settings/platform_routes.py`, `platform_service.py`, `platform_repository.py`, `platform_models.py`; `../../web/src/features/agent-settings/components/platform-default-model-settings.tsx` |
| Model resolution at Agent start           | `../../api/domains/agents/service.py`                       |
| Running vs pending model on the read model | `../../api/domains/agents/service.py`, `../../web/src/features/agents/components/pending-model-note.tsx` (note and detail-page banner) |
| Inherit/override on the Agent read model  | `../../api/domains/agents/models.py`                        |
| Inherit/override Agent counts             | `../../api/domains/agents/repository.py`                    |
| Allowlist side of the invariant           | `../../api/domains/organizations/service.py`                |
| Event name, payload, and audit support    | `../../api/domains/events/catalog.py`, `../../api/domains/events/security_audit.py` |
| UI contracts and hooks                    | `../../web/src/features/agent-settings/schemas.ts`, `../../web/src/features/agent-settings/hooks/` |
| Owner-facing surface                      | `../../web/src/features/agent-settings/components/`, `../../web/src/routes/_app/dashboard/$orgId/settings/index.tsx` |
| Shared settings shell                     | `../../web/src/components/settings/`                          |
| Agent-side inherit/override controls      | `../../web/src/features/agents/components/model-choice.tsx`, `../../web/src/features/agents/components/model-source-badge.tsx` |
| Integration coverage                      | `../../api/tests/integration/test_agent_settings.py`, `../../web/tests/e2e/settings-agent-defaults.spec.ts` |

## Related decisions

- [`2026-08-19-organization-scoped-agent-settings.md`](../adr/2026-08-19-organization-scoped-agent-settings.md)

## Change impact

Adding a setting affects the table, both DTOs, the resolver, whichever domain consumes it, the change Event payload, and this document's invariants. Changing how the default resolves affects Agent start, the model picker endpoint, the Agent read model, and the allowlist invariant on both sides — the allowlist and the default are one contract, so neither can be changed alone. Changing the authority gate affects the routes, the Organization Permission catalogue, and the 403 expectations in the integration tests.
