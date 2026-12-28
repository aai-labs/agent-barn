# LLM providers in Platform Admin settings — change log

Status: Active
Epic: AF-447
Related context: [`../llm-providers.md`](../llm-providers.md), [`../../adr/2026-11-16-provider-keys-are-platform-data-synced-to-litellm.md`](../../adr/2026-11-16-provider-keys-are-platform-data-synced-to-litellm.md), [`../costs.md`](../costs.md), [`../agent-settings.md`](../agent-settings.md), [`../../guidelines/operations.md`](../../guidelines/operations.md)

## Current state

- Delivered: slice 1, the OpenRouter key in Platform Admin settings ([feature doc](../llm-providers.md)). A Platform Administrator can read the OpenRouter key status and replace the key; saving it registers the `agentbarn:openrouter` LiteLLM route at `order: 1`. The credit balance, cost repair and the credits metric use the saved key. LiteLLM persists database routes with their provider keys encrypted under `LITELLM_SALT_KEY`; its config-file OpenRouter route is at `order: 2`, so a healthy route with a lower order is used instead.
- In transition: until a Platform Administrator saves a key, LiteLLM serves `OPENROUTER_API_KEY` through its config-file route and the API falls back to it. Each environment moves its key by hand; see the operations guide's OpenRouter key section.
- Delivered: slice 2, connections to other providers ([feature doc](../llm-providers.md)). In Platform Admin settings and through the API, a Platform Administrator can add one connection each to Anthropic, OpenAI, Gemini, xAI, DeepSeek, Fireworks and Novita, and any number of Azure and Custom connections. Any connection's key can be replaced, with a new base URL for Azure or Custom, and any connection but OpenRouter deleted. Each key is checked with its provider before it is stored, and every addition, replacement and deletion is audited. OpenRouter's key is read from the connection list and replaced through `PUT .../openrouter/key`; the OpenRouter-only routes are gone.
- Delivered: slice 3, PRs 1 to 16. LiteLLM uses the price list bundled in its image, so it changes only on a LiteLLM upgrade. The `llm_provider_model` table holds each connection's models with their prices. `GET .../{slug}/models` lists them with exact prices, and `PUT .../{slug}/models` saves them for every provider but OpenRouter, Azure's as deployments priced from the model each runs, writing each model's LiteLLM route under the connection's lock and recording `platform.llm_provider.models_changed`. `GET .../{slug}/model-catalogue` lists the models the provider lists for the stored key, read by `LlmProviderCatalogue`, with LiteLLM's chat prices from `LiteLLMClient.get_model_prices()`, and marks which are stored and whose stored prices differ. Under the connection's lock, replacing a key rewrites the LiteLLM route of each of the connection's models before the key is stored, and deleting a connection removes its routes before its models and key. A contract test checks how a real LiteLLM serves and bills these routes. In the UI, every connection but OpenRouter has a Models dialog: it ticks a provider's models, priced by LiteLLM or by typed prices, edits Azure deployments with the model each runs or typed prices, and takes a changed LiteLLM price once accepted.
- Documented: slice 3's models, routes and how LiteLLM serves and bills them, with its known limits, are in [`llm-providers.md`](../llm-providers.md#models). No separate PR 17 entry was recorded.
- Delivered: providers page layout, PRs 1 to 4. `GET .../llm-providers` reports `env_key_last4`, the last four characters of `OPENROUTER_API_KEY`, on OpenRouter while the variable is set. While it is set, the settings page shows OpenRouter's card under "Set by this deployment", with the variable's last four, any saved key, and "In use" or "Fallback". Below it, "Providers · X of Y connected" is a grid with a card per provider, connected or not, one per Azure or Custom connection, and cards to add Azure and Custom connections; providers are named by their titles, Gemini as "Google". Every connection's card has only "Manage": OpenRouter's menu leads to Organizations and Replace key, every other connection's to Models, Organizations, Replace key and Delete (AF-474, PRs 12 and 13). The providers page layout is complete.
- Delivered: AF-474, Provider Access per Organization, PRs 1 to 14 ([feature doc](../llm-providers.md#provider-access)). Each connection is open to all Organizations, none, all except the listed ones, or only the listed ones; every existing connection is `all`. Platform Administrators set it when adding a connection and change it from Manage, and each card shows it. AF-474 enforced OpenRouter's access alone; AF-484 enforces every connection's, per model, and held every connection an Organization used until AF-515 PR 1. The check runs under the connection's lock, which Organization-side writes take shared, in Agent Barn's API; LiteLLM checks only each Agent key's own model list (AF-476).
- Not yet verified: the staging check in the AF-474 plan. Since AF-515 PR 1, setting OpenRouter to all except an Organization with Agents is saved, not refused. Under only another Organization, a new Organization's picker is empty and a hire is refused. Back on all, it can pick and hire.
- Delivered: AF-476, LiteLLM refuses with `403` any model an Agent's own key doesn't list, PRs 1 to 7 ([feature doc](../llm-providers.md#provider-access)). A key, a Bot's included, lists the Agent's own model or its Organization's or the platform's default, the model its running pod started on, the decision model (every configured one until AF-514 PR 3), the Playbook Extraction model and the model of its running Playbook Extraction, so switching model in chat to anything else is refused. A key gets its list when it is made and at every start, before the pod and again once the start is saved, and a start whose list can't be set before the pod fails. A rejected decision and a Playbook Extraction set it before calling, and the 15-minute LLM budget reconciliation sets every live key's list. Verified on local k3d with a Hermes and an OpenClaw Agent.
- Not yet verified: AF-476 on staging, steps 2, 4 and 5 of the plan's verification: a running Agent's `/key/info` lists the right models, an unlisted model is refused with `403` from its pod, and a decision and a Playbook Extraction succeed. Before shipping, the plan's two read-only checks on staging and production: no running Agent with an empty `running_model`, and no Agent key asking for a model it won't list.
- Delivered: the review fixes for PR #417. The worker and the CronJobs read the API's `AGENT_DEFAULT_MODEL`, a running Playbook Extraction keeps its model on the key, and a start sets the key again once it is saved.
- Delivered: AF-484, the Organization pool, PRs 1 to 11. PR 1: model routes drop OpenRouter's `session_id`. PR 2: a provider's `402` is answered without naming OpenRouter. PR 3: allowlist entries name their connection (`openrouter/<model>`); PR 4: the allowlist editor reads and saves them. PR 5: `GET .../agents/models` offers the stored models of every live connection open to the Organization, each option naming its connection. PR 6: an allowlist saves any open connection's stored models. PR 7: an Organization's own default and a hire, a Bot's included, may use any open connection's stored model. PR 8: every connection, and each of its models, is held while an Organization uses it (removed by AF-515 PR 1). PR 9: the model pickers and the Add models dialog group the pool by connection. PR 10: [`llm-providers.md`](../llm-providers.md#provider-access) and [`agent-settings.md`](../agent-settings.md) describe the delivered pool. PR 11: `GET /platform/organizations` lists oldest first and stays stable while paged, provider cards keep one height and read "N organizations ticked", and the Organizations dialog lists the stored ones first and fits the window.
- Not yet verified: AF-484 on local k3d and staging: an Organization open only to another connection allows, defaults to and hires on its stored model, and the Agent runs on it.
- Delivered: AF-501, the platform default model, PRs 1 to 8 ([feature doc](../agent-settings.md#platform-default-model)). A Platform Administrator saves it in Platform Settings → Organizations from every live connection with a key; until one is saved it is `AGENT_DEFAULT_MODEL`. Organizations without their own default follow it, and new Organizations seed their allowlist from it. Its model and connection can't be removed. A save was refused while an Organization following it couldn't use its connection, until AF-515 PR 1.
- Not yet verified: AF-501 on local k3d and staging, the plan's demo: save an Anthropic default, hire an inheriting Agent that chats on it, and see removing that model refused.
- Delivered: AF-503, the Agent Memory and Playbook Extraction models from any connection open to all Organizations, PRs 1 to 7 ([Agent Memory](../agent-memory.md#platform-memory-processing-model), [Playbooks](../playbooks.md#model-and-billing), [holds](../llm-providers.md#provider-access)). Both pickers group the models of every live connection with a key that is open to all Organizations by connection; Agent Memory offers only models LiteLLM's map says support tools and structured responses, and Playbooks only OpenRouter models that accept `response_format` and stored models the map says support structured responses. Hindsight accepts any connection's model. Each Organization memory key lists only the memory model and the previous one. While a model is in force, its connection must stay open to all Organizations and can't drop it or be deleted.
- Verified: AF-503 on local k3d with a Gemini connection. Memory on `gemini/gemini-3.5-flash-lite`: the Organization key listed it and the previous `gemini/gemini-2.5-flash`, Hindsight's calls through it succeeded, and a fact was stored. A Playbook Extraction on it succeeded.
- Not yet verified: AF-503's refusal to remove a held model on local k3d (its refusal to narrow a holding connection's access was removed by AF-514 PR 2), and staging after the push: both cards show the OpenRouter models, and Hindsight keeps serving memory.
- Delivered: AF-514, slice 6, PRs 1 to 4. Each connection has a Platform Features switch (`platform_features`), apart from its Provider Access: whether decisions, Agent Memory and Playbook extraction may use it for every Organization ([feature doc](../llm-providers.md#the-connection)). It is on for OpenRouter and every connection open to all Organizations, off for the rest, and can't be turned off while the connection holds the Agent Memory, Playbook or decision model. The three pickers offer the connections with it on, whatever their Provider Access, replacing AF-503's "open to all Organizations" rule, and a holding connection's access can be narrowed. The decision model is chosen from OpenRouter's decision list and the stored models LiteLLM's map marks for decisions, stored as a slug, and `DECISION_MODELS` is gone ([Decisions](../decisions.md#models)). Each provider card says whether the switch is on, the Organizations and Add dialogs set it, and the Decisions picker groups its models by connection and warns while the saved model can't run.
- Not yet verified: AF-514 on local k3d, the plan's demo: narrowing OpenRouter saves, switching it off is refused, Jev answers a decision for two Organizations' Agents, and an OpenAI connection's `gpt-6-luna` answers one with OpenRouter keyless; then staging after the push.
- Delivered: AF-515, taking a provider away from Organizations ([ADR](../../adr/2026-12-03-platform-administrators-take-providers-away.md)). Narrowing a connection's Provider Access, removing one of its models, deleting it and saving a platform default no longer refuse Organizations that use them; an allowlist save checks only its new entries. After each of those saves, the running Agents and Bots cut off stop into `ERROR` with `MODEL_UNAVAILABLE`, and a Parent Agent whose Bots alone are cut off restarts without them. One the save skips because it is busy keeps running until a later save or the 15-minute LLM budget reconciliation, which stops it but never restarts a Parent Agent. The Agent's banner is titled "Model was unavailable".
- Not yet verified: AF-515 on local k3d: narrowing a provider away from Acme stops Acme's running Agent with the banner, and Beta's keeps running.

## Changes

### 2026-12-07 — AF-503 — follow-up: the Playbook picker lists only models that answer in JSON

- Found: on staging, a Playbook Extraction on `gemini/deep-research-max-preview-04-2026` failed with `model_error`. Every extraction call asks for a JSON object (`response_format`), but the Playbook picker listed any OpenRouter text model and every stored model of the other connections. LiteLLM's map flags that model without structured responses. The exact failure on staging (timeout, empty answer or text that isn't JSON) wasn't read.
- Fixed: `GET /platform/settings/playbooks/models` and the save take OpenRouter's text models that accept `response_format`, and the stored models LiteLLM's map says support structured responses, through the shared pool's stored-model filter, as Agent Memory does. While the map can't be read, the list leaves the stored models out and saving one is `503`. A model already saved stays in force until a Platform Administrator picks a listed one.
- Documented: [`playbooks.md`](../playbooks.md#model-and-billing).
- Verified: five new and changed tests in `test_platform_playbook_settings.py`, seen failing first: a catalogue model without `response_format` is neither listed nor saved; a stored model the map flags without structured responses or doesn't list is neither listed nor saved; an unreadable map leaves stored models out and refuses saving one with `503`. All 22 tests of the file pass, and the 17 model tests of `test_platform_memory_settings.py`. ruff and ty pass on the touched files. The new filters, run against the local LiteLLM's price list (3,090 entries), the 24 Gemini models stored locally and OpenRouter's live catalogue:
  - stored Gemini models: 18 listed. 6 dropped: both `deep-research-*` models, `gemini-2.5-computer-use-preview-10-2025`, `gemini-2.5-pro-preview-tts`, and the two `gemini-omni-*` models.
  - OpenRouter: 413 of 464 text models listed, `openai/gpt-4.1-mini` among them. Only three Anthropic, OpenAI or Google models are dropped: `anthropic/claude-opus-4.1`, `google/gemini-omni-1.1-flash` and `google/gemini-omni-1.2-flash`.
  - On local k3d, with Gemini's platform features on for the check, the Playbooks picker showed the same: OpenRouter 413 and Gemini 18, with no `deep-research-*` model.
- Not verified: the filter on staging's LiteLLM, whose version may flag models differently.

### 2026-12-04 — AF-515 — banner wording

- Changed: the `MODEL_UNAVAILABLE` failure reads "The agent couldn't run — its model was no longer available to this organization. Choose another model or ask a Platform Administrator, then start the agent again.", and its banner title is "Model was unavailable". The old present-tense text, "can't run" and "is no longer available", read as wrong once a Platform Administrator allowed the model again, since the failure stays shown until the Agent's next start. Failures recorded earlier keep their old text until then.
- Documented: [`agents.md`](../agents.md) quotes the new text; [`llm-providers.md`](../llm-providers.md#provider-access) says the banner stays until the next start.
- Verified: the updated unit, integration and e2e assertions, seen failing on the old text first; `test_agent_provisioning_errors.py` (31), three integration tests that check the text, and `agent-provisioning-failure.spec.ts` (9) pass. ruff, `make lint-ui` and `make check-ui` pass.

### 2026-12-03 — AF-515 — review of PR #447

- Fixed: an Agent counts as cut off when its running model, or the model it would start on, its own or its default, can no longer be used. Before, a pinned model was never checked. So a Parent Agent pinned to a model taken away, while still running another, was restarted for its cut-off Bot, its start was refused, and both ended `STOPPED` with no reason. Now both end `ERROR` with `MODEL_UNAVAILABLE`, and a pinned Agent like it stops even with no Bots.
- Fixed: a save no longer looks only at Agents running a model of the connection it changed. It checks every running Agent, so an inheriting Agent still running another connection while its default is on the one narrowed stops at once, with the administrator as actor, instead of at the next reconciliation.
- Changed: a Parent Agent restarted for its cut-off Bots records their failure as it stops, so a start refused for another reason leaves them their reason. `AgentRepository.list_running_models()` and `AgentModelCutoffService.stop_cut_off(actor_for, restart)` lose the slug.
- Documented: the [ADR](../../adr/2026-12-03-platform-administrators-take-providers-away.md) and [`llm-providers.md`](../llm-providers.md#provider-access) state the start model in the rule.
- Verified: three new tests in `test_agent_model_cutoff.py` seen failing first: the review's case (`STOPPED`, no reason, for both), a pinned Agent and an inheriting Agent left `RUNNING`. Two more cover a running Bot of a stopped Parent Agent and a suspended Parent Agent; each failed with its guard removed. All 18 tests of the file pass, in four runs; the reconcile unit tests pass.
- Not changed: a save's stops run one pod after another in one background task, so many cut-off pods can hold a worker thread for minutes; a pod not reached is left to the reconciliation. Pre-existing and left for a follow-up: `_stop_bots` sets every live Bot `STOPPED`, wiping the failure of a Bot already in `ERROR`.

### 2026-12-03 — AF-515 — PR 5

- Delivered: an Agent in `ERROR` with `MODEL_UNAVAILABLE` shows the banner title "Model no longer available" above the API's summary, instead of the fallback "The agent couldn't start".
- Changed: `TITLE_BY_CODE` in `web/src/features/agents/provisioning-failure.ts`; a `mockModelUnavailableError` builder in the e2e data support. Removed the e2e test of a 409 In-use refusal on the Organizations dialog, a refusal PR 1 took out of the API, with its `IN_USE_DETAIL` constant. The refused platform default save e2e test now mocks the API's `409` for a model no longer stored instead of the stranding refusal PR 1 removed.
- Verified: a new e2e test in `agent-provisioning-failure.spec.ts`, seen failing first on the fallback title; that spec's 9 tests and `platform-organization-settings.spec.ts`'s 9 pass. `make lint-ui` and `make check-ui` pass.
- Not verified: the rest of the e2e suite, left to CI; the banner on local k3d.

### 2026-12-03 — AF-515 — PR 4

- Delivered: the 15-minute LLM budget reconciliation ends by stopping every running Agent and Bot its Organization can no longer run, for every connection, with `SYSTEM` `llm-provider-access` as the `agent.stopped` actor. It never starts an Agent, so a Parent Agent whose Bots alone are cut off stops with them, the Bots in `ERROR` and the Parent Agent `STOPPED`.
- Changed: `OrganizationLlmBudgetService` takes `AgentModelCutoffService` and calls `stop_cut_off(None, …, restart=False)` after the Agent key models; `SWEEP_ACTOR` in `agents/model_cutoff.py`; the reconciliation comment in `helm/agentbarn-api/values.yaml`.
- Documented: [`llm-providers.md`](../llm-providers.md#provider-access) (a skipped pod is stopped by the next reconciliation) and the reconciler paragraph of the [operations guide](../../guidelines/operations.md#organization-llm-budgets).
- Verified: a new unit test (the stop runs last, slug `None`, the sweep actor, no restart) and two integration tests (an Agent a save missed ends `ERROR` with the sweep actor; a Parent Agent with a cut-off Bot stops instead of restarting), each seen failing first; the other reconcile unit tests and the repeat-stop test pass. ruff passes; ty reports 23, none in the touched files; `helm template` renders.
- Not verified: the rest of the suite, left to CI.

### 2026-12-03 — AF-515 — PR 3

- Delivered: after a Platform Administrator narrows a connection's Organizations, removes a model, deletes a connection or saves the platform default, the API stops each running Agent and Bot its Organization can no longer run, as a FastAPI background task of the route. One is cut off when its running model, or, with no model of its own, its resolved default, is on a connection that is gone, closed to the Organization or no longer stores it (`check_models`), so repeats and re-openings stop nothing. It ends in `ERROR` with `MODEL_UNAVAILABLE` and an empty `running_model`, and `agent.stopped` is staged with new status `ERROR` and the administrator as actor. A cut-off Parent Agent stops with its cut-off Bots in `ERROR` and its other Bots `STOPPED`; a Parent Agent whose Bots alone are cut off restarts without them, or, suspended, stops; a running Bot under a Parent Agent not running is marked `ERROR`. A busy lifecycle lock, a managed update in flight or a blocking restore operation leaves that pod running; errors are logged per pod.
- Changed: `AgentRepository.list_running_models(slug)`; `AgentService._stop_agent_unchecked(agent, actor, failure=None, failed_ids=())` and `_stop_bots` record the failure on the Agents named in the same save as the stop; `record_stop` sets a stopped Agent's fields; new `agents/model_cutoff.py` with `AgentModelCutoffService.stop_cut_off(slug, actor_for, restart)`. The four routes take `BackgroundTasks` and the service.
- Documented: the new [ADR](../../adr/2026-12-03-platform-administrators-take-providers-away.md) with your reason, [`IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md) (the third platform write, and why the stop is not the background exception), [`INDEX.md`](../../INDEX.md), [`llm-providers.md`](../llm-providers.md#provider-access), [`agent-settings.md`](../agent-settings.md) and [`agents.md`](../agents.md#state-model) (`RUNNING → ERROR`).
- Verified: new `test_agent_model_cutoff.py` (11): seen failing first, the module missing, then, before the routes were wired, each route test with the Agent still `RUNNING`. Now all 11 pass, in four runs, since the whole file takes just over 2 minutes. ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI. The test time went past the 5-minute budget while finding which run was slow.

### 2026-12-03 — AF-515 — PR 2

- Delivered: a start refused because the Organization can no longer use the model's connection raises `ModelUnavailable`, an `AgentProvisioningPrecondition`, with the same status and message, so a user's Start still answers `400` with the provider message and keeps the Agent's status. A Bot whose setup it fails at its Parent Agent's start is recorded as `MODEL_UNAVAILABLE`, "The agent can't run — its model is no longer available to this organization. Choose another model, or ask a Platform Administrator.", with no detail, and the Parent Agent runs. Before, that Bot said "creating the Kubernetes resources failed unexpectedly".
- Changed: `AgentProvisioningErrorCategory.MODEL_UNAVAILABLE` with code `MODEL_UNAVAILABLE`; its lead "The agent can't run" replaces the operation's (`_LEAD_BY_CATEGORY`), and `model_unavailable_failure()` builds it. `_record_provisioning_failure` uses it for a `ModelUnavailable`; a failed start answers it with `400`. A stored `MODEL_UNAVAILABLE` is rebuilt from its code, any stored detail dropped.
- Documented: [`agents.md`](../agents.md) (the categories and the precondition) and [`agent-bots.md`](../agent-bots.md).
- Verified: seen failing first: the two `test_agent_provisioning_errors.py` tests (no builder) and the Bot test in `test_agent_bots.py` (recorded `PROVISIONING_FAILED`). Now they pass, with that unit file (31), the Bot failure tests (`-k "provider_is_closed or key_models_cannot_be_set or fails_to_start_fails_its_bots"`, 4) and `test_agent_settings.py`'s refused inheriting start (1). ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI. Until PR 5 the UI banner titles it "The agent couldn't start", its fallback.

### 2026-12-03 — AF-515 — PR 1

- Delivered: Platform Administrators take a provider or one of its models away, or save a platform default, without the "In use" or stranding refusal. `PUT .../{slug}/organizations`, `PUT .../{slug}/models` and `DELETE .../{slug}` save whatever Organizations use, through allowlist entries, their own default, or their Agents' models, inherited defaults or running models. `PUT /platform/settings/default-model` saves a model Organizations following it can't use. The holds on the platform default, Agent Memory, Playbook and decision models, and OpenRouter's protections stay.
- Delivered: an allowlist save checks only its new entries, those no stored entry matches (`is_model_allowed`, globs included). So an Organization a provider was taken from can still save its allowlist with the orphaned entries the editor sends back, and with an own default a stored glob covers.
- Changed: `ConnectionInUse`, `OrganizationUse`, `LlmProviderRepository._uses` and `stranded_organizations`, the service's `_in_use` and `_what_it_uses`, `MAX_NAMED_ORGANIZATIONS` and the platform default's `STRANDED` message are gone. `replace_organizations` no longer takes `platform_default`. `LlmProviderAccessLookup.require_platform_default` returns nothing; it still takes the connection's lock shared and raises `UnknownConnection` or `ModelNotStored`.
- Changed tests: the refusal tests now expect the save: narrowing OpenRouter, or Anthropic, away from an Organization using it (allowlist, own default, live, Bot, suspended, inheriting or running Agent, environment or stored platform default) is saved with its event, and closing OpenRouter to every Organization using it is saved. Removing a used model is saved and its route removed; deleting a used connection deletes it. A platform default an Organization can't use is saved. Deleted, as they test only the removed check: the "names at most 10" test, the deleted-Agents test, "only withdrawing checks" and the two "does not hold" tests.
- Documented: [`llm-providers.md`](../llm-providers.md#provider-access) ("Taking a provider away" replaces "In use", and the API table) and [`agent-settings.md`](../agent-settings.md) (the allowlist save and the platform default save).
- Verified: seen failing first, each for the In use or stranding `409` or the allowlist `400`: 19 tests. Now they pass, with the platform default, Agent Memory, Playbook and decision holds in `test_platform_llm_provider_connections.py` (10). ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI. Running Agents still run after a narrowing (PR 3 stops them).

### 2026-12-03 — AF-514 — review of PR #444, third round

- Fixed: migration `870d30e44441` kept any saved value containing `/` as if it were already a slug, before looking in `DECISION_MODELS`. Before AF-514 a name was any key of `DECISION_MODELS` up to 100 characters, so `openrouter/fast` was a legal name, and the row only ever held a name. The upgrade now treats every saved value as a name: one in the merged map becomes its slug, and any other, one containing `/` included, stops the upgrade with nothing written. This replaces the second round's "keeps a value already shaped as a slug".
- Verified: seen failing first: `openrouter/fast` mapped to `jev-1.15` stayed `openrouter/fast`, and an unmapped `openrouter/fast` didn't stop the upgrade. Now the migration tests (11) pass; ruff and `make check-migrations` pass.
- Not verified: the rest of the suite, left to CI.

### 2026-12-03 — AF-514 — review of PR #444, second round

- Fixed: migration `870d30e44441` converted only `jev` and `openai`, so a deployment that had set `DECISION_MODELS` kept a custom saved name as the model, and a `jev` mapped elsewhere became `jev-1.14`. It now reads `DECISION_MODELS` when it is set, laid over the default map, keeps a value already shaped as a slug, and, as you chose, stops the upgrade with nothing written for a name neither map knows. The downgrade turns a slug back into its `DECISION_MODELS` name first.
- Fixed: `available` was true for any OpenRouter model while OpenRouter had a key and platform features on, so a model OpenRouter's decision list no longer offers raised no warning. It now needs that list to offer it; while the list can't be read, the model counts as offered, as you chose.
- Documented: [`decisions.md`](../decisions.md#models) (the migration and `available`) and [`operations.md`](../../guidelines/operations.md) (keep `DECISION_MODELS` set until the migration has run).
- Verified: seen failing first: the custom name and remapped `jev` cases, the unmapped name that should stop the upgrade, the downgrade back to a custom name, and the withdrawn OpenRouter model reported available. The unreadable-list case passed before too and pins the choice. Now the migration tests (9) and `test_decisions.py` (33) pass; ruff passes; `make check-migrations` passes.
- Not verified: the rest of the suite, left to CI.

### 2026-12-03 — AF-514 — review of PR #444

- Delivered: as you asked, while the saved decision model can't run and the models list has loaded empty, the Decisions alert says "Decisions are not running, and no provider offers decision models. Save an OpenRouter key, or turn on platform features for a provider whose stored models support decisions." in place of "Choose another model", which the empty picker couldn't satisfy.
- Fixed CI: `test_agents.py`'s `_PLATFORM_KEY_MODELS` still listed `openrouter/openai/gpt-6-luna-decisions`, which Agent keys no longer carry since PR 3 lists only the decision model in force; the five key tests it fed failed on `ci-api` shards 3 and 4.
- Changed tests: the Decisions mock takes `options`, and the page object's `warning()` matches both texts.
- Documented: [`decisions.md`](../decisions.md#models).
- Verified: the new Decisions test, seen failing first (the old text), and the other four in `platform-decision-settings.spec.ts` pass; the five `test_agents.py` key tests pass; ESLint, `tsc` and ruff pass.
- Not verified: the rest of the suites, left to CI.

### 2026-12-03 — AF-514 — PR 4 follow-up

- Changed: as you asked, "Platform features" in the Organizations and Add dialogs is a switch (`role="switch"`, labelled by its name and described by its hint), styled like the other switches in the app, in place of the checkbox. It still saves with the dialog's button. The page object's `platformFeaturesCheckbox()` is now `platformFeaturesSwitch()`.
- Documented: [`llm-providers.md`](../llm-providers.md#ui).
- Verified: seen failing first (no switch found): the 3 tests that use it. Now they, the card line test and the short-window test pass; ESLint and `tsc` pass.
- Not verified: the rest of the UI suite, left to CI.

### 2026-12-03 — AF-514 — PR 4

- Delivered: the switch in the UI. Each provider card, OpenRouter's under "Set by this deployment" included, shows "Platform features on" or "Platform features off" below its Provider Access, and the shared minimum card height grows by that line (`min-h-[17.125rem]`). The Organizations dialog has a "Platform features" checkbox below the access options, as stored, described as "Decisions, Agent Memory and Playbook extraction may use {title} for every Organization, whatever is chosen above.", and its save sends it with the access; a refusal shows the API's message and keeps the dialog open. The options, list and checkbox now scroll above the buttons, so the list keeps its height in a short window. The Add dialog has the same checkbox, unticked, and sends `platform_features`.
- Delivered: the Decisions picker reads `connection`, so the shared card groups its models by connection, and the settings read `available`. While it is false, an alert above the card says "Decisions are not running. {model}'s provider has no key, has platform features off, or no longer offers it. Choose another model."
- Changed: as you approved, `deployment-provider-card.tsx` shows the line too. The test mocks carry `platform_features` (the Organizations mock reads it from the connection row) and decision slugs with their connections and `available`; `organizationCheckboxes()` counts only the Organizations list, so the new checkbox isn't counted. The existing Organizations and add save assertions include `platform_features`.
- Documented: [`llm-providers.md`](../llm-providers.md#ui) (the card line, both dialogs) and [`decisions.md`](../decisions.md#models) (the grouping and the alert).
- Verified: seen failing first: the 10 new or changed provider tests (no card line or checkbox, saves without `platform_features`) and 2 of the 4 decision tests (no groups, no alert). Now `platform-llm-providers.spec.ts` (72) and `platform-decision-settings.spec.ts` (4) pass, after two fixes they found: the short-window test caught the checkbox overlapping the list, and the card-height test the taller connected card. `make lint-ui` and `make check-ui` pass.
- Not verified: the rest of the UI suite, left to CI, and the demo on local k3d.

### 2026-12-03 — AF-514 — PR 3

- Delivered: decision models from live lists. `OpenRouterClient.list_decision_models` reads `GET /models?output_modalities=decisions`, cached apart from the catalogue. `LiteLLMModelPrice.supports_decisions` is set when a map entry's `supported_endpoints` lists `/v1/decisions`. `PlatformModelPool.options` takes `catalogue` to read OpenRouter's models from another list. `GET .../decisions/models` answers `{value, label, connection}` options: OpenRouter's decision models whose ids `MODEL_ID_PATTERN` accepts, so not the `~` aliases, then stored models marked for decisions, among the live connections with a key and platform features on. `PUT .../decisions` takes `{connection slug}/{model id}`: `422` when not listed, `503` while OpenRouter's list or LiteLLM's map it needs can't be read, and `409` "{model} is no longer offered by {connection}. Nothing was saved." when `require_platform_model` refuses it under the settings lock. The read and the save carry `available`.
- Changed: `DECISION_MODELS` and its start-up check are gone; `DECISION_DEFAULT_MODEL` is a slug, `openrouter/typesafe/jev-1.14` unless set. Migration `870d30e44441` (down `d6d200ac64d0`) turns a saved `jev` or `openai` into its slug; the downgrade turns them back and any other model into `jev`. `decide` lost `model=`, which no caller passed, and the fallback for a saved name no longer configured; it keeps `timeout_seconds`. Agent keys list the decision model in force in place of every configured one. The decision model in force holds its connection as the Agent Memory and Playbook models do, with `{use}` "Decisions": `add`, `replace_models`, `replace_organizations` and `delete` take `decision_default`.
- Changed tests: `test_decisions.py` is rewritten to slugs, with OpenRouter's decision list and LiteLLM's map mocked; the tests for configured names, a per-call `model`, slugs from configuration and a saved name no longer configured are gone. `test_config_decisions.py` keeps one test, the default slug. `test_agent_key_models.py` expects the default slug on keys. `test_platform_llm_provider_organizations.py` sets `DECISION_DEFAULT_MODEL` off OpenRouter, as it does the other two fallbacks, and its switch-off refusal covers the decision model.
- Documented: [`decisions.md`](../decisions.md) (asking, models, calls and the key list), [`llm-providers.md`](../llm-providers.md) (the connection, the holds, the lock order, the key list and the API), [`domain-events.md`](../domain-events.md) (the event now carries slugs) and [`operations.md`](../../guidelines/operations.md) (`DECISION_DEFAULT_MODEL`); `.env.spec` documents `DECISION_DEFAULT_MODEL` alone.
- Verified: seen failing first: the client tests on the missing `list_decision_models` and `supports_decisions`, the decision settings tests on `supports_decisions`, the config test on the old default `jev`, the Organizations tests on the old start-up check refusing `DECISION_DEFAULT_MODEL`, and the migration tests on the missing revision. Now the OpenRouter (36) and LiteLLM (53) client tests, `test_config_decisions.py` (1), `test_decisions.py` (31), the migration tests (5) and `test_agent_key_models.py` (21) pass, as do the Organizations tests run with `-k "platform_features or holds or narrowing or adding"` (21), the connections tests with `-k "held or delet"` (28), and the decision callers in `test_agent_task_schedule_intent.py` and `test_agent_task_turn_end.py` (18). `make check-migrations` shows the one head `870d30e44441`; ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI. A live decision through a stored model's route, and the prices LiteLLM bills for it, wait for the demo after PR 4.

### 2026-12-03 — AF-514 — PR 2

- Delivered: Agent Memory and Playbook extraction use connections with platform features on. `PlatformModelPool.options` takes `platform_features_only` in place of `all_organizations_only` and skips connections with the switch off; both pickers pass it. `require_platform_model`, which both saves call under the connection's shared lock, raises `ProviderNotOpen`, answered `409` "{model} is no longer offered by {connection}. Nothing was saved.", unless the connection has platform features on. A connection open only to some Organizations, or none, is offered and saved once its switch is on.
- Changed: the holds no longer refuse access other than "All organizations": a connection holding the Agent Memory or Playbook Extraction model, OpenRouter included, can be narrowed, and a connection a held model names can be added with any access while its switch is on. `PLATFORM_MODEL_NEEDS_ALL` and `_needs_all` are gone, and `PlatformModelInUse` no longer carries the connection's name, which only that message used. The models-save, delete and Platform Features holds stay.
- Changed tests: `anthropic_connected` (`test_platform_memory_settings.py`) and `a_connection` (`test_platform_playbook_settings.py`) take `platform_features`, on unless told otherwise; memory's also takes `keyed`. The memory test refusing a connection set to `only` and the Playbook cases leaving out `only` and `none` now expect them listed and saved with the switch on. The two Organizations tests refusing to narrow OpenRouter while it holds a model, and to add Anthropic with `only` while a fallback names it, now expect both saved.
- Documented: [`llm-providers.md`](../llm-providers.md) (the connection, the holds, the lock order and the API), [`agent-memory.md`](../agent-memory.md#platform-memory-processing-model) and [`playbooks.md`](../playbooks.md#model-and-billing); as you approved, [`operations.md`](../../guidelines/operations.md) says `MEMORY_DEFAULT_MODEL` and `PLAYBOOK_DEFAULT_MODEL` need a connection with platform features on, which can't then turn them off.
- Verified: seen failing first: for memory and Playbooks, a connection with the switch off was still listed (2), a connection set to `only` or `none` with the switch on was left out (3), and the switch turned off after the first check was saved (2); narrowing OpenRouter while it holds either model (2) and adding Anthropic with `only` and the switch on while a fallback names it (1) were refused. The keyless cases passed before too. Both settings files (45), the Organizations file (65) and the direct dependents in `test_platform_llm_provider_connections.py` and `test_platform_default_model.py` run with `-k "held or memory or playbook or option or pool or models"` (78) pass. ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-03 — AF-514 — PR 1

- Delivered: a Platform Features switch on each connection. Migration `d6d200ac64d0` (down `58be5b1ae52e`) adds `llm_provider_connection.platform_features`, not null, default off, and turns it on for OpenRouter and for every connection open to all Organizations; the downgrade drops it. `GET .../llm-providers`, `GET` and `PUT .../{slug}/organizations` carry it. `PUT .../{slug}/organizations` takes an optional `platform_features`, kept when left out, and `POST .../llm-providers` takes it, off unless sent. A change records the new Platform-scoped `platform.llm_provider.platform_features_changed`, projected to Security Audit; a save changing access too records both, access first, and an add with it on records it after `created`. Turning it off while the connection holds the Agent Memory or Playbook Extraction model (the saved one, else its fallback), and adding a connection with it off whose slug a held model names, are refused with `409` "{model} is the {use} model, so {connection} must keep platform features on. Choose another model first. Nothing was saved." (`PlatformFeaturesHeld`), before the access refusal.
- Changed: `tests/steps/database.py` reseeds OpenRouter with platform features on, as the migration leaves it. The existing test that adds a connection with narrowed access while a fallback names it now sends `platform_features: true`, so it still reaches the access refusal. As you approved, the exact-read assertions in `test_platform_llm_providers.py` and `test_platform_llm_provider_connections.py` include `platform_features`, and `test_event_handler_registry_wiring.py` checks the new event reaches only Security Audit.
- Documented: [`llm-providers.md`](../llm-providers.md) (the connection, the holds, the API and events), [`domain-events.md`](../domain-events.md), and "Platform Features" in [`CONTEXT.md`](../../../CONTEXT.md).
- Verified: 4 new migration tests, 13 new cases in `test_platform_llm_provider_organizations.py` and 3 new event unit tests, all seen failing first (missing revision or column, `422` on the new field, the field absent, the event unregistered). The four exact reads in that file failed too until they named the field. The Organizations file passes (65), as do the migration tests run (7), `test_domain_events.py` with the registry wiring (110), and the two sibling read tests (2). `make check-migrations` shows the one head `d6d200ac64d0`; ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-02 — AF-503 — review fix: a stale memory read can't narrow a newer key

- Fixed: the review of PR #441 found that a memory runtime read took the model settings before the Organization's key lock and set the key's list after it, so a read that outlived Hindsight's 45-second timeout could write `[A]` over a newer read's `[B, A]`, refusing calls on B with `403` until the next read. `MemoryKeyRepository.resolve` now reads the settings (`read_models`) and sets the list (`apply_models`) under `organization-memory-key:{org}`, and returns the key with its models; `create` receives them. A new key's list is set before its row is stored, so a key whose list can't be set is revoked.
- Verified: the new `test_a_read_stalled_before_its_key_update_cannot_undo_a_newer_read` in `test_memory_key_lifecycle.py`, seen failing first with the last list `[MEMORY_DEFAULT]`, stalls one read inside `set_key_models`, changes the model, and starts a second read; it passes. The whole file passes (16), also as `--shard=1/2` and `--shard=2/2` (8 each), with the memory runtime and memory settings cases (13). `make check-migrations` shows the one head `58be5b1ae52e` after the staging merge; ruff passes; ty reports 23, none in the touched files.
- Checked: staging's test sharding and shared API app need no change to this branch's tests: none of their files changed in the merge, they don't depend on each other's order, and they change `Config` only through their own injector.
- Not verified: the rest of the suite, left to CI.

### 2026-12-02 — AF-503 — PR 7

- Documented: [`agent-memory.md`](../agent-memory.md#platform-memory-processing-model) describes the picker and its filters, the save's refusals, the narrowed Organization key and migration `58be5b1ae52e`; [`playbooks.md`](../playbooks.md#model-and-billing) the Playbook picker and its refusals; [`llm-providers.md`](../llm-providers.md#provider-access) the held models, the "All organizations" rule and the lock order; [`operations.md`](../../guidelines/operations.md) that `MEMORY_DEFAULT_MODEL` and `PLAYBOOK_DEFAULT_MODEL` may name any connection's model and what it must be.
- Verified on local k3d, with a Gemini connection: the memory and Playbook pickers offered its stored models, and both saves passed (`200`). After a save, the Organization memory key listed exactly the memory model and the previous one, dropping the model before that. Hindsight's calls on `gemini/gemini-3.5-flash-lite` succeeded and stored a fact. A Playbook Extraction on it succeeded (1 conversation, 2 memories). Calls on `gemini/gemini-2.5-flash` reached Google through the key and were refused there (`404`, not offered to new Google keys).
- Not verified: the two `409` refusals in the demo.

### 2026-12-02 — AF-503 — PR 6

- Delivered: the Agent Memory and Playbook Extraction cards group their models by connection. `PlatformMemoryModelsSchema` and `PlatformPlaybookModelsSchema` take each option's `connection`, which `ModelSettingCard` already groups by; no component changed. Refusals show through the cards' and dialogs' existing error text.
- Changed: the memory and Playbook model mocks in `platform-memory-data-support.po.ts` and `playbook-data-support.po.ts` give each option `connection: "OpenRouter"`, as the API does, as you approved; without it the schemas refuse them.
- Verified: in `platform-memory-settings.spec.ts` and the new `platform-playbook-settings.spec.ts`, the picker shows OpenRouter's and Anthropic's models under their groups, both seen failing first (no groups), and saving `anthropic/claude-haiku-4-5` sends it, which passed before too. Both specs, `platform-decision-settings.spec.ts` and the Playbook model test in `agent-playbooks.spec.ts` pass (10), as do `make lint-ui` and `make check-ui`.
- Not verified: the demo on local k3d, yours; the rest of the suite, left to CI.

### 2026-12-02 — AF-503 — PR 5

- Delivered: the Agent Memory model and the Playbook Extraction model, each the saved one else `MEMORY_DEFAULT_MODEL` or `PLAYBOOK_DEFAULT_MODEL`, hold their connection. Read in the save's transaction under the connection's exclusive lock, after the platform default check and before the In use check (`_held_models` in `llm_providers/repository.py`): a models save removing a held model and deleting its connection are refused with `409` "{model} is the {use} model. Choose another one first. Nothing was saved."; a save of Provider Access other than "all" on a connection holding one, and adding a connection with such access whose slug a held model names, are refused with `409` "{model} is the {use} model, so {connection} must stay open to all organizations. Choose another model first. Nothing was saved.". `{use}` is "Agent Memory" or "Playbook extraction". `PlatformModelInUse(model, use, connection)` carries the connection's name for the second message. `add`, `replace_models`, `replace_organizations` and `delete` take `memory_default` and `playbook_default`, passed from config.
- Consequence, as you chose: while either model is an OpenRouter model, OpenRouter can only be open to all Organizations; both fallbacks are OpenRouter models.
- Changed: `test_platform_llm_provider_organizations.py`'s `_setup` sets both fallbacks to models of a slug no test adds, as the plan allows, so its existing tests still test In use.
- Verified: nine new cases, eight seen failing first (`200` or `204`, or the In use refusal): a models save removing the held model, for Agent Memory and Playbook, saved and from the environment; deleting a connection holding one (two); narrowing OpenRouter while it holds either model (two); adding Anthropic with "only" while the memory fallback names it. Removing another model and narrowing OpenRouter once both models moved to Anthropic are saved; the latter passed before too. These, the platform default holds, the OpenRouter In use refusals and adding with each access pass (27). ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-02 — AF-503 — PR 4

- Delivered: each Organization's memory key lists only the Agent Memory model and the previous one. Migration `58be5b1ae52e` (down `583bde2f03d1`) adds the nullable `platform_memory_settings.previous_model`, which `PlatformMemoryRepository.set_model` writes when the model changes. `PlatformMemoryRepository.runtime_models(default)` returns the saved model, else `MEMORY_DEFAULT_MODEL`, then the previous one while it is set. `LiteLLMClient.generate_memory_key(org_id, models)` creates a key with that list instead of `[]`. Every runtime read with a bank calls `set_key_models(key, models)` after the key is resolved, which writes only on a difference, so existing `[]` keys are narrowed at their next read; a `LiteLLMError` answers `503` "Memory processing credentials are unavailable.". The platform's own memory key is not changed.
- Changed: the two existing `generate_memory_key` calls in `test_memory_litellm_budget_contract.py` pass `[SERVED_MODEL]`, as the plan allows. A new case there, against the pinned LiteLLM, expects a memory key listing another model to be refused `SERVED_MODEL` with `403`, as `test_agent_key_models_litellm_contract.py` does for Agent keys.
- Verified: three new cases in `test_memory_key_lifecycle.py`, each seen failing first: a new key is created with `[current]`; a read sets the key to `[current]`, and after a change to `[current, previous]`; a failed `set_key_models` answers `503`. They pass, with `test_missing_memory_key_is_replaced_but_a_blocked_key_is_not` and the memory settings tests that read the runtime model and save one (6). `make check-migrations` shows one head; ruff passes; ty reports 23, none in the touched files.
- Not verified: `test_memory_litellm_budget_contract.py`, new case included; locally its pinned LiteLLM didn't start within the 2-minute run limit twice, so it is left to CI. The rest of the suite, left to CI.

### 2026-12-02 — AF-503 — PR 3

- Delivered: Hindsight accepts a memory model of any connection. `helm/hindsight/files/memory_model.py` checks the model from the runtime settings against `<slug>/<model_id>`, the API's `SLUG_PATTERN` and `MODEL_ID_PATTERN`, instead of `startswith("openrouter/")`. A model that doesn't match still fails the operation for a bank with "Organization memory processing settings unavailable".
- Verified: new `api/tests/unit/test_hindsight_memory_model.py`, which loads the file with `runpy` and stubs its HTTP call. `anthropic/claude-haiku-4-5` resolving with the Organization's key was seen failing first (refused); `openrouter/openai/gpt-4.1-mini` resolving and `Anthropic/x`, `/x` and `x` being refused passed before too. All five and `test_hindsight_key_hook.py` pass; ruff passes on the new test.
- Not verified: Hindsight on local k3d, which comes before the demo after PR 6; the rest of the suite, left to CI.

### 2026-12-02 — AF-503 — PR 2

- Delivered: the Agent Memory model can be any model of a live connection with a key that is open to all Organizations. `GET /platform/settings/agent-memory/models` lists OpenRouter's models with text, tools and structured responses, in catalogue order, then the stored models whose LiteLLM map entry (the model's `litellm_price_key`, else `litellm_price_key(provider_type, model_id)`) has `supports_function_calling` and `supports_response_schema`, each option naming its `connection`. While OpenRouter's catalogue can't be read it lists the others instead of answering `503`; while LiteLLM's map can't be read it leaves the stored models out. `PUT` takes `<slug>/<model_id>`; a model not listed is refused with `422`, an OpenRouter model while the catalogue can't be read and a stored model while the map can't be read with `503` "The model catalog is unavailable.". Under lock `732914105`, the save takes the connection's lock shared and re-checks it (`require_platform_model`) before `allow_memory_models`, refusing with `409` "{model} is no longer offered by {connection}. Nothing was saved."; `prepare` now takes `(session, previous)`.
- Changed: `LiteLLMModelPrice` gains `supports_function_calling` and `supports_response_schema`, true only when the map entry's value is `true`. `PlatformModelPool.options` takes a `stored_filter` and `price_map_required`; it reads the map once per call, only when a connection other than OpenRouter has models.
- Verified: the new `test_litellm_client.py` case, seen failing first (no such attribute), and the 16 `get_model_prices` cases pass. Five new cases in `test_platform_memory_settings.py`: four seen failing first (no `connection`, no stored model listed, the `^openrouter/` pattern): the list includes the stored model with both flags and leaves out two missing one; a save stores it and allows it on the memory key; an unreadable map refuses it with `503` and still lists OpenRouter; a model removed after the first check is refused with `409` and the key is not touched. The fifth, a model on a connection open only to listed Organizations is refused with `422`, passed before too, refused then by the old pattern. The whole file (24) and the pool listing cases of `test_platform_default_model.py` and `test_platform_playbook_settings.py` (5) pass. ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-02 — AF-503 — PR 1

- Delivered: the Playbook Extraction model can be any model of a live connection with a key that is open to all Organizations. `GET /platform/settings/playbooks/models` lists OpenRouter's text models in catalogue order, then the other connections' stored models, each option naming its `connection`; while OpenRouter's catalogue can't be read it lists the others instead of answering `503`. `PUT` takes `<slug>/<model_id>`; a model not listed is refused with `422`, an OpenRouter model while the catalogue can't be read with `503`. Under the Playbook settings lock, the save takes the connection's lock shared and re-checks it (`LlmProviderAccessLookup.require_platform_model`), refusing with `409` "{model} is no longer offered by {connection}. Nothing was saved." when the connection is gone or without a key, no longer stores the model, or isn't open to all Organizations.
- Changed: the platform pool moved from `PlatformDefaultModelService._options` to `PlatformModelPool.options` in `llm_providers/platform_pool.py`, with its option class, now `PlatformModelOption`. The platform default keeps its behaviour: `litellm/` values and OpenRouter's catalogue sorted by id, as you chose over sorting every list. `PlatformPlaybookRepository.set_model` runs `in_transaction(session)` after its lock, as the platform default's does; the Playbook pipeline test's setup step passes a no-op, as you approved, and `agent_settings/platform_routes.py` imports the moved class, as you approved.
- Verified: the six new cases in `test_platform_playbook_settings.py`, each seen failing first (no `connection`, no stored model listed, the `^openrouter/` pattern): the list includes Anthropic's stored model after OpenRouter's; a connection set to `only` or `none`, or without a key, is neither listed nor saved (`422`); saving Anthropic's model stores it with one event; a model removed after the first check is refused with `409`. The whole file (16), `test_platform_default_model.py` unchanged (19) and the three pipeline tests using the changed step pass. ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-02 — AF-501 — second review fixes

- Fixed: merging `staging` left two Alembic heads, `c0080b8aab42` and `ccf1daffb6a9`; the merge revision `583bde2f03d1` joins them, made with `make merge-heads` and written in the style of the other merge revisions.
- Changed: saving a platform default model off OpenRouter no longer reads OpenRouter's catalogue (`PlatformDefaultModelService._options(with_catalogue=...)`). The LLM budget reconciliation reads the platform default once per run instead of once per Agent (`AgentKeyModelService.reconcile`); `sync` and a start still read it themselves.
- Documented: once a platform default is saved, `AGENT_DEFAULT_MODEL` is no longer read and there's no way back to it, as you chose over a reset; saving the variable's own model while none is saved pins it and records the event ([`agent-settings.md`](../agent-settings.md#platform-default-model), `.env.spec`, `helm/agentbarn-api/values.yaml`).
- Not changed, as you chose on 2026-12-01: only an Organization without its own default that has an Agent following the default blocks a save.
- Verified: four new tests. Saving an Anthropic model doesn't read the catalogue, and a reconciliation over two inheriting Agents reads the default once, each seen failing first (called once; read twice). A deleted inheriting Agent doesn't block a save, and clearing an own default holds the platform default lock, both guarding code that already worked: each passed, then failed with its guarded line removed (`Agent.deleted_at IS NULL`; the clear's `hold_platform_default`), and passed again once the line was back. `test_platform_default_model.py` (19), `test_agent_key_models.py` (20) and the clear tests in `test_agent_settings.py` (8) pass. `make check-migrations` shows one head; ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-01 — AF-501 — review fixes

- Fixed (review of PR #436): an inheriting hire, a Bot's included, and a model change to inherit took the platform default lock only when their Organization had no default of its own, and read that own default outside their transaction. So a hire could read the own default, the Owner clear it, a Platform Administrator save a platform default on a connection closed to the Organization, and the hire commit an Agent following it. Each now takes the platform default lock shared before reading either default (`AgentService._held_default_model`, `SelectionValidator.model_pool_lock`), so the platform default save waits for the write and counts its Agent.
- Fixed (docs): [`llm-providers.md`](../llm-providers.md#provider-access) said an Organization's creation locks OpenRouter; since PR 2 it locks the platform default model's connection. The lock order there and in [`agent-settings.md`](../agent-settings.md#platform-default-model) now says when the platform default lock is taken.
- Verified: the two new tests in `test_agent_hire_provider_access.py`, each seen failing first with the platform default lock free: an inheriting hire and a model change to inherit, in an Organization with its own default, hold it during their in-transaction check. The whole file passes (23), as do the six Agent Settings tests that move an Agent to or from the default. ruff passes; ty reports 23, none in the touched files.
- Not included: from reading the code, not reproduced, an older race of the same kind from AF-484. A hire reads the own default, the Owner clears it, and the platform default's connection is withdrawn from the Organization before the hire commits; the hire holds only its own default's connection lock. Closing it needs the Organization's settings row locked by hires and own-default writes.
- Not verified: the rest of the suite, left to CI.

### 2026-12-01 — AF-501 — PR 8

- Documented: [`agent-settings.md`](../agent-settings.md#platform-default-model) describes the platform default model, its routes, locks and card, and the resolution and seeding through it; [`llm-providers.md`](../llm-providers.md#provider-access) the platform pool's key rule, the hold on the default's model and connection, the lock order and new Organizations' seeding; [`domain-events.md`](../domain-events.md) `platform.default_model.changed`; [`rbac/IMPLEMENTATION-BRIEF.md`](../rbac/IMPLEMENTATION-BRIEF.md) that `/platform/settings/default-model` follows the Platform settings rule, as you approved. `agent-settings.md`'s Boundaries no longer says a platform layer of defaults doesn't exist.
- Changed: Current state. The `LITELLM_SALT_KEY`, `STAGING_LITELLM_SALT_KEY` and `PUBLIC_LITELLM_SALT_KEY` blocker is removed: the three GitHub secrets exist, created on 2026-11-16. "Next: slice 3, PR 17" now says slice 3 is documented in `llm-providers.md`, with no PR 17 entry recorded.
- Verified: each statement against the source on this branch. No code changed, so no tests were run.

### 2026-12-01 — AF-501 — PR 7

- Delivered: Platform Settings → Organizations shows a "Default model" card under Organization settings (`PlatformDefaultModelSettings`, `usePlatformDefaultModel` in the agent_settings UI feature). It names the platform default model, "Set by" "This deployment" while `updated_at` is null, else "A Platform Administrator", "Applies to" "Organizations without their own default" and "Changes reach Agents" "At their next start". Edit opens a picker of `GET .../models`, one group per connection in list order; Save sends `PUT` `{model}` and shows a refusal's message. A save refreshes the agent settings queries and the Agents model list.
- Changed: `ModelSettingCard`'s `ModelOption` takes an optional `connection`; options with it are grouped under their connection, the others stay in one group as before. The comment "Kept in sync with AGENT_DEFAULT_MODEL." is removed from `use-models.ts`.
- Verified: the four new tests in `platform-organization-settings.spec.ts`, each seen failing first with no "Default model" card: the card names the model and "This deployment"; the picker groups the models under OpenRouter and Anthropic; a save sends the model and shows "A Platform Administrator"; a `409` shows its detail. The whole spec (9), `platform-memory-settings.spec.ts` and `platform-decision-settings.spec.ts` (6) pass, as do `make lint-ui` and `make check-ui`.
- Not verified: the demo on local k3d, yours; the rest of the suite, left to CI.

### 2026-12-01 — AF-501 — PR 6

- Delivered: the platform default model and its connection are held, even while nothing uses them. A models save that would remove the platform default model, and deleting its connection, are refused with `409` "{model} is the platform default model. Choose another one first. Nothing was saved." The default is the saved one, else `AGENT_DEFAULT_MODEL`, read in the save's or delete's transaction under the connection's exclusive lock, before the In use check (`PlatformDefaultInUse` in `llm_providers/repository.py`). A platform default save takes that connection's lock shared, so the two can't cross.
- Verified: the four new cases in `test_platform_llm_provider_connections.py`, each seen failing first with `200` or `204`, with the default saved and from the environment: a models save removing the default's model and deleting its connection are refused, changing no model, route or row and recording no event. Removing another model still saves (two cases, which passed before too). These and the In use and related tests selected with them pass (104). ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-01 — AF-501 — PR 5

- Fixed: a write that puts an Agent on the platform default read it only before its transaction, so a platform default save in between could leave the Agent following a model whose connection is closed to its Organization. Each now reads the default again in its transaction, under the platform default lock taken shared (`AgentSettingsLookupService.hold_platform_default`, `PlatformAgentSettingsRepository.hold_platform_default`), before the connection's shared lock: a hire, a Bot's included, that inherits (`AgentService._held_default_model` in `_create_agent`'s `in_transaction`); a model change to inherit, through `SelectionValidator.model_pool_lock`, so Agent update, Template selection and restore; and an Organization clearing its own default. A platform default save takes that lock exclusive, so either the write waits for the save or the save sees the write's Agent. Every taker takes the platform lock before any connection lock.
- Verified: the four new tests, each seen failing first with `201` or `200`: an inheriting hire and Bot (`test_agent_hire_provider_access.py`) and clearing an own default (`test_agent_settings.py`), with the platform default moved to an Anthropic connection closed to the Organization after the first `check_models`; and a model change to inherit, with the default moved after `model_pool_lock` builds its check. The default moved after the first `check_models` was still seen by the model change, since `model_pool_lock` resolves after it. Each now answers `400` "This organization can't use Anthropic. Ask a Platform Administrator." and writes nothing. `test_agent_hire_provider_access.py` and the non-start tests in `test_agent_settings.py` (60), the default tests in `test_agent_restore_points.py` (20) and `test_agent_runtime_digest.py` (20) pass. ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-01 — AF-501 — PR 4

- Delivered: `PUT /platform/settings/default-model` saves the platform default model, for Platform Administrators only. The model must be one `GET .../models` lists: an OpenRouter model needs the catalogue (`503` "The model catalog is unavailable." when it can't be read), and any other must be stored on its connection; otherwise `422` "Choose one of the listed models." In one transaction the save takes the platform default lock (`hashtextextended('platform_default_model', 0)`) exclusive, then the model's connection lock shared, and checks again that the connection is live with a key and, off OpenRouter, stores the model, else `409` "{model} is no longer one of {connection}'s models. Nothing was saved." It is refused with `409` "{connection} isn't open to {names}, whose Agents follow the platform default. Nothing was saved." while an Organization without its own default has a live Agent, a Bot's included, following the default and can't use the connection; up to 10 are named, as In use does. It then saves the row and records `platform.default_model.changed` (`previous`, `current`, `actor_display`, `subject_display` "Default model"), handled by the security audit. Saving the current model returns it and records nothing.
- Changed, as you chose: only connections with a key are in the platform pool, so `GET .../models` leaves out, and the save refuses, a connection without a saved key, and OpenRouter unless it has a saved key or `OPENROUTER_API_KEY` is set (`LlmProviderAccessLookup._keyed`).
- Added: `LlmProviderAccessLookup.require_platform_default` and `LlmProviderRepository.stranded_organizations`; `PlatformAgentSettingsRepository.set_model(..., in_transaction)`. `LlmProviderAccessLookup` now injects `Config`.
- Changed: `api/developer_docs/operations-v1.json` lists the `PUT`, as you approved.
- Changed (tests): the PR 3 pool tests give their connections keys and set `OPENROUTER_API_KEY`.
- Verified: the twelve new cases in `test_platform_default_model.py`, each seen failing first (`405` for the save, the keyless options listed): an Owner's `PUT` is `403`; keyless providers are left out and refused; a save stores, returns `updated_at` and records one event, and a repeat records none; a model outside the pool is `422`; an OpenRouter model with an unreadable catalogue is `503`; a model removed after the first check is `409`; an Organization with an inheriting Agent and Anthropic `all_except` it is `409` naming it; with its own default, or no inheriting Agent, the save succeeds; inside the save a second session can't take the platform lock shared. All 17 tests in the file pass, as do `test_domain_events.py`, `test_event_handler_registry_wiring.py` and `test_public_api_contract.py` (108). ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-12-01 — AF-501 — PR 3

- Delivered: Platform Administrators read the platform default model and its pool. `GET /platform/settings/default-model` returns `{model, updated_at}`, with `updated_at` null while `AGENT_DEFAULT_MODEL` applies. `GET .../models` lists `{value, label, connection}`: OpenRouter's catalogue as `litellm/openrouter/<id>` labelled by name, then every other live connection's stored models as `litellm/<slug>/<model_id>` labelled by model id, whoever each connection is open to; connections OpenRouter first and then by name, models by id. An unreadable OpenRouter catalogue is logged and leaves out only OpenRouter's options. Both routes refuse anyone but a Platform Administrator with `403`.
- Added: `agent_settings/platform_models.py` (`PlatformDefaultModelOption`, and `PlatformDefaultModelUpdate` for PR 4's save, its `model` pattern built from `SLUG_PATTERN` and `MODEL_ID_PATTERN`), `PlatformDefaultModelService` and `platform_default_model_router`, registered in `api_app.py`. `LlmProviderAccessLookup.live_models()` reads `LlmProviderRepository.live_models()`; `open_models` now shares its connection and model queries.
- Changed: `api/developer_docs/operations-v1.json` lists the two operations, as you approved.
- Verified: the five tests in the new `test_platform_default_model.py`. The three for `403` and the read failed first with `404`; the two pool tests failed first on a test setup error (an Anthropic-type connection with another slug), fixed by using an OpenAI connection, and then passed. `test_agents_models_catalog.py` (18) and `test_public_api_contract.py` pass. ruff passes; ty reports 23, none in the touched files.
- Not verified: the rest of the suite, left to CI.
- Moved: the plan's `403` for `PUT` is tested in PR 4, which adds the route.

### 2026-12-01 — AF-501 — PR 2

- Delivered: a new Organization's allowlist starts with the platform default's entry only when that default's own connection can serve it, not only while OpenRouter is open. `LlmProviderAccessLookup.initial_allowed_models(session, fallback)` reads the saved platform default in the creator's session (`LlmProviderRepository.stored_platform_default`), else uses `fallback`, removes `litellm/`, and seeds it when the connection is live and open to Organizations not created yet and, off OpenRouter, stores the model, checked as `require_models` is under the connection's shared lock; otherwise it seeds `[]`. `_check_models`, `pool_connection_held` and `_pool_connection` accept `None` for an Organization not created yet. The five creators are unchanged.
- Changed (tests): `test_llm_provider_access.py` seeds `openrouter/anthropic/claude-sonnet-4.5` instead of `anthropic/claude-sonnet-4.5`, since its seed sets only OpenRouter's access, as you approved.
- Verified: the three new password sign-up cases in `test_new_organization_provider_access.py`, each seen failing first: a saved Anthropic default open to new Organizations seeds `anthropic/claude-sonnet-4-5`, and one closed to them or not stored on Anthropic seeds `[]`. The two existing OpenRouter password sign-up cases and the four seed cases in `test_llm_provider_access.py` pass. ruff passes; ty reports 23, none in the touched files.
- Not verified: the Google sign-up, platform user and new Organization seed cases, left to CI.

### 2026-12-01 — AF-501 — PR 1

- Delivered: the platform default model is read from the new one-row table `platform_agent_settings` before `AGENT_DEFAULT_MODEL`. `AgentSettingsLookupService.platform_default_model()` returns the saved row's model through `PlatformAgentSettingsRepository.read`, else `AGENT_DEFAULT_MODEL`, which falls back to the code default. Every resolve goes through it, so Agent Settings' `effective_default_model` and the model an inheriting Agent starts on follow the row. In use counts an inheriting Agent on the saved default too: `_uses` resolves `coalesce(own default, saved row, AGENT_DEFAULT_MODEL)` in the caller's session. Nothing writes the row yet; PR 4 adds the save.
- Added: migration `c0080b8aab42` creates the table, shaped like `platform_playbook_settings`: `id = 1` (`ck_platform_agent_settings_singleton`), `model`, `updated_at` and `updated_by`. `PlatformAgentSettings` and `PlatformDefaultModelRead` are in `agent_settings/models.py`. `database_is_clean` truncates the table.
- Release impact: the migration creates no row, so every environment keeps the model it runs today.
- Verified: the two new tests, each seen failing first: in `test_agent_settings.py`, a stored default is `effective_default_model` and what an inheriting Agent starts on; in `test_platform_llm_provider_organizations.py`, an Agent inheriting a stored Anthropic default holds Anthropic. All of both files pass (47 and 48), as does `test_retained_columns_autogenerate.py`. There is one migration head. ruff passes; ty reports 23, all Windows-only `os` and `fcntl` members outside the touched files.
- Not verified: the rest of the suite, left to CI.

### 2026-11-30 — AF-484 — second review fix: a start holds its connection until `running_model` is saved

- Fixed: a start checked its model without a lock, then created the pod and saved `running_model` later. In between, the Organization could move its default and drop the connection's allowlist entry, so In use counted nothing on the connection, it was withdrawn, and the start still saved `running_model` on it with `200`. `_persist_started` now checks the Agent's `running_model` and its started Bots' again in the save's transaction (`save_with_lifecycle_event(in_transaction=...)`), under each connection's shared lock, after the Agent row lock, as PR B does for model changes. On a refusal the start answers `400` with the provider message, and `_undo_start` removes the pod, its ConfigMap and Secret, revokes the credential gateway and stops the Bots; the Agent's row is left as it was.
- Fixed: `test_closure_covers_exactly_the_assembly_methods` failed in CI after review fix A, since `_assemble_agent` now reaches `_require_pool`; the expected set adds it and `_require_pool_to_start`. As with any change to the start path, running Agents report `update_available` until their next start.
- Verified: the new test `test_openrouter_withdrawn_while_an_inheriting_agent_starts_on_it_undoes_the_start`, seen failing first with `200`; the 8 start tests in `test_agent_settings.py`, `test_agent_hire_provider_access.py` (18) `test_agent_runtime_digest.py` (20) and four Bot start tests in `test_agent_bots.py` pass; ty (17, the baseline) and ruff pass.
- Not verified: a Bot whose own model's connection is withdrawn mid-start (the same check covers it; no test), and the rest of the suite, left to CI.

### 2026-11-30 — AF-484 — review fix D follow-up: every deploy repairs the routes

- Changed: the `agentbarn-api` chart runs `repair_llm_provider_routes --apply` on every install and upgrade as the plain Job `<release>-llm-provider-route-repair-<revision>`, shaped like the Business Action backfill Job, so no one has to run it by hand after AF-484. It is not a Helm hook, so a failure doesn't fail the deploy. `llmProviders.routeRepair.enabled` turns it off; the [operations guide](../../guidelines/operations.md#litellm-model-routes) describes it.
- Verified: `helm template` renders the Job with the API image, the shared Secret and `worker.resources`, and leaves it out when disabled.
- Fixed: as first committed, the Job couldn't reach LiteLLM: it loaded only the shared Secret, but `LiteLLMClient` reads LiteLLM's master key from the `litellm` Secret through the Kubernetes API. On local k3d every connection was reported `FAILED` on all three tries. The Job now sets `K8S_NAMESPACE`, `K8S_KUBECONFIG_PATH`, `LITELLM_BASE_URL` and `LITELLM_SECRET_NAME` and mounts the kubeconfig, as the LLM budget reconciler CronJob does.
- Verified: on local k3d, the Job completed on its first try and reported `0 route(s)` for each of the three keyed connections.
- Not verified: the Job's run on staging or production.

### 2026-11-30 — AF-484 — review fix D: an operator script repairs older routes

- Added: `python -m api.scripts.repair_llm_provider_routes`, dry-run by default, `--apply` to write. A route written before AF-484 PR 1 lacks `additional_drop_params` and got it only at its connection's next models save or key replacement. The script calls `PlatformLlmProviderService.repair_routes`: for each keyed connection but OpenRouter, under the connection's lock (`LlmProviderRepository.read_locked`), it counts the routes LiteLLM lists differently from the stored models and key, or lists with no model, and with `apply` reconciles them through `_reconcile_routes(only_changed=True)`. A connection LiteLLM can't be read or updated for is reported, and the rest still run. The [operations guide](../../guidelines/operations.md#litellm-model-routes) says to run it once per environment after deploying AF-484.
- Not verified: whether any provider rejects `session_id` on an older route; the review left this open too. The script hasn't been run on staging or production.
- Verified: the four new tests in `test_platform_llm_provider_connections.py`, seen failing first: a dry run reports a differing route and writes nothing, `apply` rewrites only that route, matching routes are not written, and a LiteLLM failure is reported. ty (17, the baseline) and ruff pass. The rest of the suite is left to CI. On local k3d, run against the three keyed connections from a copy of the API code in the `agentbarn-api` pod: with one Gemini route written without `additional_drop_params`, a dry run reported `gemini: 1 route(s)`, `--apply` rewrote it, and a second dry run reported `0 route(s)` for every connection, with the field back on the route.

### 2026-11-30 — AF-484 — review fix C: the `litellm` slug is reserved

- Fixed: a Custom or Azure connection could take the slug `litellm`, but its models could never be allowed: `pool_name` and `connection_slug` strip a leading `litellm/`, so the entry `litellm/gpt-4o` lost its connection and was refused with the catalogue message. Adding such a connection is now refused with `422`, "The slug can't be litellm." (`GATEWAY_SLUG`, `SLUG_RESERVED` in `llm_providers/service.py`), before the key is checked. The add dialog shows the message as it shows the other slug refusals.
- Not changed: a `litellm` connection added before this change is left as it is, so its models still can't be allowed. Staging and production need checking by hand for one; any found is renamed by hand.
- Verified: the new `litellm` case in `test_a_slug_that_breaks_the_rules_is_refused_before_the_key_is_checked`, seen failing first, and the other 30 cases selected with it pass; ruff passes.

### 2026-11-30 — AF-484 — review fix B: Agent model writes take the connection's shared lock

- Fixed: an Agent's model change, a Template selection and a restore replay checked only the allowlist, with no connection lock. Since In use stopped counting every live Agent, a write in flight could commit a model on a connection whose entry had just been removed and which had then been withdrawn. These writes now check the model the Agent will run when it changes (the new model, or the resolved default when it is cleared): first without the lock (`SelectionValidator.ensure_model_on_pool`, also in `resolve`, so a restore refuses before its Job), then in the write's transaction under the connection's shared lock (`model_pool_lock`, passed as `in_transaction` to `update_scalar_fields_with_event` and `select_pin`, run after the Agent row lock).
- Changed: the provider-refusal-to-`400` mapping moved from `AgentService._require_pool` to `selection.require_pool`, which `AgentService._require_pool` now calls.
- Verified: the five new tests, each seen failing first: in `test_agent_hire_provider_access.py`, an update and a selection onto a closed OpenRouter, and the same with OpenRouter withdrawn between the two checks; in `test_agent_restore_points.py`, a recorded configuration that would put the Agent back on a closed default. All of `test_agent_hire_provider_access.py` (18), and the 86 existing restore-configuration, selection and Agent model tests in `test_agent_restore_points.py`, `test_agents.py` and `test_agent_settings.py`, pass; ty (17, the baseline) and ruff pass.

### 2026-11-30 — AF-484 — review fix A: clearing a default and starting check the provider

- Fixed: clearing an Organization's own default skipped provider access, so inheriting Agents could move onto the platform default after its connection was withdrawn from the Organization, and start then ran them on it. Clearing now checks the platform default (`AgentSettingsLookupService.platform_default_model`) as a default save does: first without a lock, then under the connection's shared lock in the save's transaction. It is refused with `400` while that connection isn't open. This reverses the AF-474 rule that clearing is always allowed, as you chose.
- Fixed: starting an Agent (`_assemble_agent`, so Bots and every restart too) checks that the model it will run is on a connection open to the Organization, and is refused with `400` without changing its status or `running_model`.
- Changed (tests): `test_agent_settings.py` names the platform default's connection (`litellm/openrouter/gpt-5-mini`), and the AF-474 test that clearing without OpenRouter access succeeds now expects the refusal.
- Verified: the four new tests in `test_agent_settings.py`, each seen failing first, including the review's sequence (an Anthropic default, OpenRouter withdrawn, then clearing) and a withdrawal between the two checks; all of `test_agent_settings.py` (45), `test_agent_hire_provider_access.py` (14) and `test_agent_key_models.py` (19) pass; ruff and ty (17, the baseline) pass.

### 2026-11-30 — AF-484 — API test data

- Changed (tests): the first full API run in CI for this branch failed six tests that still named models the old way. Four in `test_agents.py` and `test_memory_gateway.py` gave an Agent `litellm/gpt-5` or `litellm/gpt-5-mini`, which names no connection, so the access check refused it with a 400 (PR 6); they now use `litellm/openrouter/gpt-5` and `litellm/openrouter/gpt-5-mini`. Two in `test_agent_allowlist.py` used allowlist entries without their connection (PR 3); they now use `openrouter/openai/gpt-4*` and `openrouter/openai/*`.
- Verified: the six tests and the rest of `test_agent_allowlist.py` pass; ruff passes on the three files.

### 2026-11-30 — AF-484 — connected count

- Changed: "Providers · X of Y connected" counts Custom the way it counts Azure, as you chose after the local check: once in Y always, and once in X while any Custom connection holds a saved key. Before, Custom counted in neither, so adding a Custom endpoint left the heading unchanged.
- Changed (tests): the five heading assertions in `platform-llm-providers.spec.ts`.
- Verified: those five tests, seen failing first; `make lint-ui` and `make check-ui` pass. The whole spec was not run here; it runs past two minutes.

### 2026-11-30 — AF-484 — staging merge

- Changed: the staging merge brings no conflicting logic. Migration `e5cf3c9a7c31` is a no-op revision that joins this branch's `e5c2a9d4b7f1` with staging's `463f987cd60d` (AF-461), so there is one head again.
- Changed (tests): `settings-agent-defaults.spec.ts` "shows model cards with catalog information" measures the checkbox against the Add models dialog's scrolling list again (`xpath=../../..`). PR 9's connection groups put a group between them.
- Verified: `make check-migrations` finds one head; `test_allowlist_connection_migration.py` and the AF-461 test that downgrades through this branch's migration pass; all of `settings-agent-defaults.spec.ts` passes (11); ruff, ty (17, the baseline), `make lint-ui` and `make check-ui` pass. The full API suite was not run here.

### 2026-11-27 — AF-484 — PR 11

- Fixed: `GET /platform/organizations` ordered by `updated_at` alone, so Organizations sharing it, as a bulk update leaves them, had no defined order: each page could order them differently, listing one on two pages and another on none, and an Organization saved between two page reads moved to the end and was listed twice. It now orders by `created_at`, then `id`, which never change, so a new Organization lands last. This changes the order of the Platform Organizations list, the Organization picker and the stats panel too: oldest first instead of least recently updated first.
- Changed: a provider card reads "All organizations except N ticked" and "N organizations ticked" ("1 organization ticked") instead of "All except N" and "Only N". Every card is at least as tall as a connected one (`CARD_MIN_HEIGHT`), and the grid makes every row as tall as the tallest (`auto-rows-fr`), so no card changes height when a provider connects.
- Fixed: the Organizations dialog lists the Organizations it opened with ticked first, without a search, and leaves them out of the pages below, so a ticked Organization on a page not yet loaded is shown; under a search the list is the endpoint's results. The dialog is a column limited to the window, so a long list scrolls and Save stays inside it at a short window height.
- Changed (tests): the card label assertions in `platform-llm-providers.spec.ts`.
- Verified: the new tests, each seen failing first: in `test_platform_admin_operations.py`, 30 Organizations sharing one save time read in pages of 12 come once each in `id` order, the same on a second read, and an Organization saved between page reads is neither repeated nor skipped; in `platform-llm-providers.spec.ts`, the new labels, a ticked Organization on page 2 listed first and once, Save inside the dialog at a 480 px tall window, and every card as tall as a connected one with or without a connection. The existing list test, four dialog and grid tests in the spec, `make lint-ui`, `make check-ui`, ruff and ty pass.
- Follow-up: the AF-484 check on local k3d and staging.

### 2026-11-27 — AF-484 — PR 10

- Changed (docs): [`llm-providers.md`](../llm-providers.md) "Role in the system" says Organizations allow, default to and hire on the models of every connection open to them. "Provider Access" replaces "Only OpenRouter's access is enforced yet" with "Checked per model": the check, its four refusals, what `GET .../agents/models`, the allowlist, default and hire writes, an Agent's model change and a restore, and a new Organization each do, and the known limit that a new Organization's allowlist reads OpenRouter's access even when the platform default is on another connection. "No race" and "Waits" name every connection's lock; the Enforced by LiteLLM list gives a non-OpenRouter example; the `PUT .../organizations`, `PUT .../models` and `DELETE` rows state their in-use `409`s. [`agent-settings.md`](../agent-settings.md) states that the catalog dialog and the default picker group models by connection.
- Changed (docs): Current state drops the slice 2 note that other providers' keys don't reach LiteLLM, the AF-474 note that only OpenRouter's access is enforced, and PR 12: Venice is connected as a Custom endpoint, so AF-484 is PRs 1 to 11.
- Verified: each new statement against the source: `LlmProviderAccessLookup` and `_check_models` (`lookup.py`), the refusal mappings in `OrganizationService`, `AgentSettingsService` and `AgentService`, `initial_allowed_models` and its four callers, the exclusive lock in `add`, `replace_key`, `replace_models`, `replace_organizations` and `delete` (`repository.py`), and `_runtime_model_name` (`key_models.py`). No code changed, so no tests ran.
- Follow-up: PR 11, the Organization list order, the provider card label and height, and the Organizations dialog.

### 2026-11-27 — AF-484 — PR 9

- Delivered: the model menu of the hire dialog and of an Agent's model choice, and the Organization default picker, list the pool under a heading per connection: OpenRouter first, then the other connections by name, each connection's models by label. A current value the pool no longer offers is listed above the groups. Search spans every connection and hides a connection with no match. The selected model now stays in its connection's group instead of being moved to the top.
- Delivered: in Settings → Models, an allowed model of another connection shows its provider from its value (`litellm/anthropic/claude-sonnet-4-5` reads "anthropic") and its stored prices, and the Add models dialog groups the catalogue by connection, OpenRouter first, with a description that no longer names OpenRouter alone. A Gemini model shows the Google Gemini icon.
- Changed: `formatModelName` strips `litellm/openrouter/`, else `litellm/`, so an Agent on another connection reads `anthropic/claude-sonnet-4-5` on its card, detail page, pending-model note and the resource usage views, and a model stored without a connection reads without `litellm/`. `ModelOptionSchema` keeps `connection`.
- Changed (tests): `agent-detail-page.spec.ts` "shows model name in the phone header" expects `gpt-5-mini` and `agent-pending-model-banner.spec.ts` "names the running and pending models" expects "Maya is still running on gpt-5-mini", since their mocked `litellm/gpt-5-mini` no longer shows its prefix.
- Verified: the new tests, each seen failing first: in `hire-dialog.spec.ts`, the model menu groups OpenRouter then Anthropic, searches across them and hires on `litellm/anthropic/claude-haiku-4-5`, and an Agent on Anthropic reads `anthropic/claude-sonnet-4-5`; in `settings-agent-defaults.spec.ts`, the default picker lists a value it no longer offers above the groups, and an Anthropic allowed model shows "anthropic" with $3 / $15 per 1M tokens while the Add models dialog groups by connection and saves `anthropic/claude-haiku-4-5`. The two edited tests and the hire dialog's four model tests pass; `make lint-ui` and `make check-ui` are clean. The rest of the touched specs were not run here and are left to CI.
- Follow-up: PR 10, the docs for the delivered pool.

### 2026-11-27 — AF-484 — PR 8

- Delivered: "in use" applies to every connection. An Organization uses one through an allowlist entry `<slug>/…`, its own default `litellm/<slug>/…`, or an Agent not deleted, Bots and suspended Agents included, whose model, inherited default (its Organization's own, else the platform default) or `running_model` is `litellm/<slug>/…`; a model is used through the same three, named exactly. Under the connection's exclusive lock, `409` refuses withdrawing access from an Organization that uses it, a models save that would remove a used model ("Anthropic model claude-haiku-4-5 is still used by …"), and deleting a used connection; the last two are checked before LiteLLM's routes are touched, so nothing changes. OpenRouter now counts only uses on OpenRouter: an Organization whose allowlist, default and Agents are all on Anthropic no longer holds it.
- Changed: `LlmProviderRepository._uses(session, connection, platform_default, model_ids=None)` replaces `_openrouter_uses` in `replace_organizations`, `replace_models` and `delete`, which take `platform_default`; `PlatformLlmProviderService` passes `AGENT_DEFAULT_MODEL` and answers `409` with `_in_use` for models saves and deletes too. [`llm-providers.md`](../llm-providers.md#provider-access) "In use" describes the rule; its "No race" paragraph still names OpenRouter alone until PR 10.
- Changed (tests): the OpenRouter own-default fixture in `test_platform_llm_provider_organizations.py` stores `litellm/openrouter/openai/gpt-4o`, the form a saved default has, and the test that another connection is never in use is replaced.
- Verified: the new tests, each seen failing first: in `test_platform_llm_provider_organizations.py`, withdrawing Anthropic from an Organization using it through an entry, its own default, an explicit Agent, an inheriting Agent and `running_model`, and an Agent inheriting a platform default on Anthropic, each answer `409`; an Agent on Anthropic doesn't hold OpenRouter. In `test_platform_llm_provider_connections.py`, a models save removing a used model and deleting a used connection answer `409` and change nothing. An Organization using only OpenRouter doesn't hold Anthropic, and a models save removes a model nobody uses. 38 in-use and access tests and 107 delete and save tests across both files pass.
- Follow-up: PR 9, pickers grouped by connection.

### 2026-11-27 — AF-484 — PR 7

- Delivered: an Organization's own default and a hire, a Bot's included, are checked per model instead of against OpenRouter alone. The default names its model; a hire names the model the Agent will run, its own or, when it inherits, the resolved default. That model's connection must be live and open to the Organization, and a model off OpenRouter must be stored on it. Each is checked first without a lock and again in the write's transaction under the connection's lock taken shared. The refusals are PR 6's: `NO_LLM_PROVIDER` when no connection is open, `PROVIDER_NOT_OPEN` naming the connection, `MODEL_NOT_STORED`, and for a connection that is deleted or never existed "Model '{model}' does not match any known models in the catalog." So an Organization with only Anthropic open can make an Anthropic model its default and hire on it, and a hire inheriting the OpenRouter platform default is refused with "This organization can't use OpenRouter." A refused hire still releases its LiteLLM key. Only an OpenRouter default is still checked against OpenRouter's catalogue.
- Changed: `AgentSettingsService._update_default_model` and `_ensure_selectable_default`; `AgentService._create_agent`. [`agent-settings.md`](../agent-settings.md#invariants) states the default and hire rules.
- Changed (tests): the platform default in the 71 test files that set `AGENT_DEFAULT_MODEL` to `litellm/gpt-5-mini`, which names no connection, is now `litellm/openrouter/gpt-5-mini`, with the four assertions derived from it in `test_agents.py` and `test_agent_bots.py`; `test_create_agent_with_model` hires on `litellm/openrouter/gpt-5`.
- Release impact: an Agent's model update and restore replay still check only the allowlist, as the spec designs. Until PR 8 a connection can be withdrawn or deleted, or lose a model, while a default or an Agent uses it.
- Verified: the new tests in `test_agent_settings.py` (an Anthropic default saves with OpenRouter closed without reading its catalogue; a closed connection and an unknown model are refused; a model removed after the first check is refused under the lock) and `test_agent_hire_provider_access.py` (a hire and a Bot on Anthropic succeed with OpenRouter closed; inheriting the OpenRouter default is refused for both; a model removed while the key is made refuses the hire and releases the key) each failed first. Both files' access tests pass (29), as do 62 hire, Bot creation and edited-assertion tests in `test_agents.py` and `test_agent_bots.py`. The other 66 test files with the new default were not run here and are left to CI.
- Follow-up: PR 8, in use for every connection.

### 2026-11-27 — AF-484 — PR 6

- Delivered: an Organization's allowlist can name the stored models of any live connection open to it, as `<slug>/<model_id>`, matched exactly; globs stay OpenRouter-only. A save with entries checks every entry, first without a lock and then in its own transaction under each named connection's lock taken shared, in slug order, so a withdrawal or a models save can't commit in between. Each refusal is `400`:
  - no connection open to the Organization: "This organization has no LLM provider. Ask a Platform Administrator." (`NO_LLM_PROVIDER`);
  - an entry whose connection isn't open to it: "This organization can't use {connection name}. Ask a Platform Administrator." (`PROVIDER_NOT_OPEN`), OpenRouter included;
  - a model its open connection doesn't store, or a glob off OpenRouter: "Model '{entry}' is not one of {connection name}'s models." (`MODEL_NOT_STORED`);
  - an entry whose connection is deleted or never existed: the catalogue message "Model pattern '{entry}' does not match any known models in the catalog.", as before.

  New `openrouter/` entries are still checked against OpenRouter's catalogue, and stored ones are still kept; a save with no new OpenRouter entry no longer reads the catalogue.
- Changed: `llm_providers/access.py` (`connection_slug`, `connection_model_id`, the messages, `UnknownConnection`, `ModelNotStored`, and `ProviderNotOpen` naming its connection); `LlmProviderAccessLookup.check_models` and `require_models` over `LlmProviderRepository.pool_connection` and `pool_connection_held`; `OrganizationService.update_organization`, which replaces the OpenRouter-only gate.
- Release impact: until PR 7 an Organization can allow another connection's model but can't yet make it its default or hire on it, and until PR 8 that connection can still be withdrawn, deleted or lose the model while an allowlist names it; a later save naming the entry is then refused. [`agent-settings.md`](../agent-settings.md#invariants) states the new allowlist rule; [`llm-providers.md`](../llm-providers.md#provider-access) still describes OpenRouter-only access until PR 10.
- Verified: `test_organization_update_models.py` (26 pass). The new tests (a stored Anthropic model saves beside OpenRouter entries and with OpenRouter closed without reading its catalogue; an unknown model, a glob, a closed connection and OpenRouter closed are refused with their messages; a model removed after the first check is refused under the lock; a save's connection can't be taken exclusive until it commits) each failed first; the deleted-connection case already answered as kept. `test_llm_provider_access.py` (6) passes.
- Follow-up: PR 7, default and hire on any open connection.

### 2026-11-27 — AF-484 — PR 5

- Delivered: `GET /organizations/{id}/agents/models` offers the Organization's pool: OpenRouter's catalogue while OpenRouter is open to it, as before, plus the stored models of every other live connection open to it, filtered by the allowlist unless `catalog=true`. Every option carries `connection`, the connection's name. A stored model's option is `litellm/<slug>/<model_id>`, labelled by its model id, with `pricing` `{prompt, completion}` from its stored per-token prices and no `contextLength`. The resolved default comes first, then OpenRouter in catalogue order, then the other connections by name, each by model id. The default is appended only while its connection is open, so an Organization with only other connections open isn't offered the OpenRouter platform default. With no connection open the list is empty.
- Changed: `LlmProviderRepository.open_models` and `LlmProviderAccessLookup.open_models` read the live connections open to an Organization with their stored models, without a lock; `AgentService.list_models` builds the options from them.
- Release impact: the allowlist editor's full catalogue now lists other connections' models, but saving one is refused with `400` until PR 6, and a hire on one until PR 7; without such entries the other pickers offer none of them. The UI ignores `connection` until PR 9. [`llm-providers.md`](../llm-providers.md#provider-access) still describes OpenRouter-only access until PR 10.
- Verified: `test_agents_models_catalog.py` (18 pass). The new tests that an open connection's models are offered with their connection and prices, that with OpenRouter closed only the open connection is offered and no platform default, and the order, each failed first; the closed and deleted cases guard the filter. In `test_openrouter_client.py`, the three `list_models` tests pass with `open_models` stubbed, two of them seen failing first on the missing `connection`.
- Follow-up: PR 6, the allowlist saves any open connection's models.

### 2026-11-27 — AF-484 — PR 4

- Delivered: the Organization settings **Allowed models** editor reads and saves `openrouter/<id>` entries. A stored entry matches the catalogue value `litellm/<entry>`, an `openrouter/` glob still expands against the catalogue, and an entry the catalogue no longer has is still kept and shown, named without `openrouter/`. A save sends each ticked model as `openrouter/<id>`.
- Changed: `web/src/features/agent-settings/allowed-models-utils.ts` (`toEntry`, `entryLabel`) and `components/allowed-models-section.tsx`.
- Verified: `settings-agent-defaults.spec.ts`, 9 pass. The new tests that a save sends `openrouter/…` and that an `openrouter/` glob expands, and the unavailable-models test with `openrouter/` fixtures, each failed first on the old code. `make lint-ui` and `make check-ui` pass.
- Follow-up: PR 5, the pool is offered.

### 2026-11-27 — AF-484 — PR 3

- Delivered: an Organization allowlist entry names its connection, `<connection slug>/<model>`. Migration `e5c2a9d4b7f1` prefixes every stored entry with `openrouter/`, globs and `openrouter/…` ids included; its downgrade strips one `openrouter/` and drops other connections' entries. `is_model_allowed` and `filter_models_by_allowlist` match the stored model without `litellm/`, and OpenRouter's catalogue as `openrouter/<id>`. A save strips `litellm/` from incoming entries and refuses, with `400`, a new entry that doesn't start with `openrouter/`, until PR 6 opens other connections. New Organizations are seeded with `openrouter/<platform default>`. The allowlist's refusals name models as entries, such as `'openrouter/qwen/qwen3.6-plus'`.
- Changed: `agents/selection.py` (`pool_name`), `agents/service.py`, `organizations/service.py`, and the seeds in `auth/google_sign_in.py`, `auth/service.py` and `users/service.py`. The test Organization defaults to `["openrouter/*"]`. [`agent-settings.md`](../agent-settings.md#invariants) describes the format, and [`domain-events.md`](../domain-events.md) notes that `organization.model_allowlist.changed` entries carry the connection from this migration on.
- Release impact: the UI still sends bare OpenRouter ids until PR 4, so these two ship together.
- Verified: the migration tests (own database) and `test_openrouter_client.py` (34); in `test_organization_update_models.py`, the new tests for an entry naming another connection and a `litellm/` prefix, seen failing first, and the whole file; `test_new_organization_provider_access.py`; and the default and pinned-model refusals in `test_agent_settings.py` (33 integration tests). The other moved tests (`test_agents.py`, `test_agents_models_catalog.py`, `test_integration_setup.py`, `test_organizations.py`, `test_organization_updated_event.py`, `test_platform_llm_provider_organizations.py`, `test_trial_onboarding_migration.py`, the rest of `test_agent_settings.py`) were not run here and are left to CI.
- Follow-up: PR 4, the UI reads and sends the new entries.

### 2026-11-27 — AF-484 — PR 2

- Delivered: when a provider answers `402`, both runtimes' in-pod LLM proxies (`api/domains/agents/scripts/hermes/healthz-server.py`, `api/domains/agents/scripts/openclaw/healthz-server.js`) reply "The model provider's account has run out of credit. Ask a Platform Administrator to add credit." instead of naming OpenRouter and its credits page. A spent Agent Barn limit keeps its own notice.
- Changed: the scripts are part of the runtime config digest (`runtime_digest.py`), so after deploy every running Agent reports `update_available` and shows the new text once it restarts.
- Verified: `test_a_provider_out_of_credit_is_answered_without_naming_a_provider` in `test_agent_llm_error_proxy.py`, for Hermes and OpenClaw, seen failing first on the old text, and `test_a_spent_limit_outside_chat_completions_stays_a_terminal_402` pass.
- Follow-up: PR 3, allowlist entries name their connection.

### 2026-11-27 — AF-484 — PR 1

- Delivered: every model route sends `additional_drop_params: ["session_id"]`, so OpenRouter's sticky-routing `session_id`, which Hermes sends on its main call, no longer reaches any other provider. `openrouter/*` still forwards it.
- Changed: `build_model_deployment` (`litellm_deployments.py`); the contract test's `ChatCompletionsStub` records request bodies; the stand-in LiteLLM routes in `test_platform_llm_provider_connections.py` carry the field. A route written before this change is rewritten at its connection's next models save or key replacement. [`llm-providers.md`](../llm-providers.md#litellm-routes) describes the field and the contract.
- Verified: `test_llm_provider_litellm_deployments.py` (15 pass) and the new contract test `test_a_model_route_drops_openrouters_session_id_and_openrouter_keeps_it` against LiteLLM v1.108.6, each seen failing first; the other two contract tests pass, including "a save that changes nothing writes no route", so LiteLLM lists the field back unchanged. `test_platform_llm_provider_connections.py` (110) and `test_platform_llm_providers.py` (29) pass.
- Follow-up: PR 2, provider-neutral 402 text.

### 2026-11-26 — AF-476 — review fix 3 for PR #417

- Fixed: a start set the key's list before the pod was created, but stored `running_model` only once the start was saved, after `create_deployment`. A sync in between (the 15-minute reconciliation, a rejected decision, a Playbook Extraction) read the Agent with no `running_model` and, for an inheriting Agent whose Organization default had just changed, wrote a list without the model the pod was starting on. Each Agent and Bot now sets its list again once its start is saved, under the same per-Agent lock, so the last write reads the stored `running_model`. The parent's runs right after `_persist_started`, each Bot's right after it is saved. A failure is logged by Agent id and the start stands; the next reconciliation lists the model from `running_model`.
- Changed: `_sync_started_key_models` is reached from `_provision_and_start`, so it is in the runtime config digest's closure and `test_agent_runtime_digest.py` lists it. The digest already changes with AF-476, since `_provision_and_start` changed in PR 4, so after deploy every running Agent with a recorded digest reports `update_available` until it restarts.
- Changed: a start now calls `set_key_models` twice per Agent. LiteLLM is written only when the list changed, so the second call costs one `/key/info` read when nothing moved.
- Documented: [`llm-providers.md`](../llm-providers.md#provider-access)'s start bullet.
- Verified: new tests in `test_agents.py` and `test_agent_bots.py` (a sweep during the start, after the Organization default changed, leaves the started model on the key; a failed second sync still leaves the Agent or Bot `RUNNING`), each seen failing first; `test_start_agent_sets_its_keys_models_to_the_started_model` now expects the second call. The key-model and named start tests in `test_agents.py`, `test_agent_provisioning_failures.py` and the start, key and failure tests in `test_agent_bots.py` pass. The rest of `test_agents.py`'s start tests were not run: they didn't fit in a 2-minute run.

### 2026-11-26 — AF-476 — review fix 2 for PR #417

- Fixed: a key listed only the current Platform Playbook model, so after a Platform Administrator changed it mid-run, the next sync of the source Agent's key (the 15-minute reconciliation, a start, a rejected decision) dropped the model the run had started on, and its next call would fail `model_unavailable`. A key now also lists the model stored on the Agent's `RUNNING` Playbook Extraction, read by the new `PlaybookExtractionRepository.running_models()`, until the run ends. A run stores its model before its own sync, so the model is listed from that sync on. Queued, finished and cancelled runs add nothing.
- Documented: [`llm-providers.md`](../llm-providers.md#provider-access)'s list of what a key holds, and [`playbooks.md`](../playbooks.md#model-and-billing).
- Verified: new tests in `test_agent_key_models.py` (a running run's model is listed; other statuses, a run without a model and another Agent's run add nothing) and `test_playbook_pipeline.py` (a sweep during a run, after the Platform model changed, still lists the run's model), each seen failing first; `test_agent_key_models.py`, `test_playbook_pipeline.py` and the key-model tests in `test_agents.py`, `test_agent_bots.py`, `test_decisions.py` and `test_organization_llm.py` pass.

### 2026-11-26 — AF-476 — review fix 1 for PR #417

- Fixed: `AGENT_DEFAULT_MODEL` was set only on the API Deployment, so the event worker and the LLM budget reconciliation CronJob resolved an Agent's default from the code default (`litellm/openrouter/z-ai/glm-5.2`) and could set a key's list without the deployment's default. The chart now puts it in the shared Secret (`templates/secret.yaml`), which every chart workload but Memory's loads whole through `envFrom`, the worker and the CronJobs included, and only when `agentDefaultModel` is set, so an unset value still leaves the code default. The API Deployment no longer sets it itself. Starts made from the worker and the CronJobs now resolve the same default as the API too.
- Added: `make check-agent-models` (`api/scripts/check_agent_model_charts.py`) renders the chart with and without `agentDefaultModel`. It checks that the shared Secret carries the variable only when it is set, that no workload sets its own, and that the API, the event worker and the LLM budget reconciler load the Secret. It runs in the API workflow's lint job and has a row in the [testing guide](../../guidelines/testing.md). It failed before the chart change.
- Verified: `make check-agent-models`, `check-workflows`, `check-api-probes` and `check-restore-points` pass; ruff and ruff format pass, and ty is at its existing 17 diagnostics. No chart version bump; that is left to release preparation.

### 2026-11-26 — AF-476 — PR 7

- Documented as delivered: [`llm-providers.md`](../llm-providers.md#provider-access)'s "Enforced in Agent Barn's API only" is now "Enforced by LiteLLM": what a key lists, when it is set, the `403` (`key_model_access_denied`), that switching model in chat to anything else is refused, and that saving an allowlist, a default or a platform model doesn't touch keys. Its Read when names `AgentKeyModelService`. The line on Provider Access for other connections names AF-474's later slices, and the LiteLLM routes section no longer says Agent keys carry no model list.
- Documented: [`decisions.md`](../decisions.md#calls-billing-and-failures), the retry after a rejection; [`playbooks.md`](../playbooks.md#model-and-billing), the sync before a run's first model call, replacing "Agent keys allow every model"; [`costs.md`](../costs.md) and the [operations guide](../../guidelines/operations.md#organization-llm-budgets), the model lists in the 15-minute reconciliation and what it logs.
- Changed: `Current state` lists AF-476 as delivered and the staging checks still to do, and the AF-474 line no longer says enforcement is in Agent Barn's API only.
- Verified on local k3d after PR 6, at `203ffda3`, with a Hermes and an OpenClaw Agent following the default `z-ai/glm-5.2`:
  1. One reconcile pass logged `Agent key models reconciled (2 keys, 0 updated)`, since the starts had set both lists. With the Hermes key's list emptied by hand, the next pass logged `(2 keys, 1 updated)` and put it back.
  2. Each key's `/key/info` lists `openrouter/z-ai/glm-5.2`, `openrouter/openai/gpt-6-luna-decisions`, `openrouter/typesafe/jev-1.14` and `openrouter/openai/gpt-4.1-mini`, as it already did at hire.
  3. Both Agents replied in web chat. Their spend logs show only `openrouter/z-ai/glm-5.2`, and neither runtime log has a `403`.
  4. From the Hermes pod, with its own key, `openrouter/openai/gpt-5-nano` was refused with `403 key_model_access_denied` and `openrouter/z-ai/glm-5.2` answered `200`.
  5. `DecisionService.decide` answered through `jev` and `openai`, and a Playbook Extraction succeeded on `openrouter/openai/gpt-4.1-mini`, with no failure to set a list logged.
  6. With `qwen/qwen3.6-plus` added to the allowlist and made the Organization default, the save left the keys as they were. After a stop and start, the OpenClaw key listed `openrouter/qwen/qwen3.6-plus` and no longer `openrouter/z-ai/glm-5.2`, and the Agent replied on the new model with no `403`.
- The cluster's memory requests didn't fit the full stack (about 8.5Gi on a 7.76GiB Docker Desktop VM), so Firecrawl was scaled to 0 for this run. That is the local machine's setting, not a chart change.

### 2026-11-26 — AF-476 — PR 6

- Delivered: `AgentKeyModelService.reconcile()` sets the list of every live Agent holding a key, Bots included, in every Organization, with `sync_by_id` for each, so each write takes that Agent's lock and reads it as stored. It reads them with `AgentRepository.list_llm_budget_targets()`, as the Agent spend limit reconciliation does. It is best effort: an Agent whose list can't be set is logged by Agent id and the rest go on, then the number that failed is logged; a pass with none failed logs how many keys it checked and how many it changed. It does nothing while LiteLLM isn't configured.
- Delivered: `OrganizationLlmBudgetService.reconcile_llm_budgets`, the 15-minute `llm-budget-reconciliation` CronJob, calls it after `reconcile_key_budgets()`. It isn't called while LiteLLM isn't configured. So the first pass after deploy sets the list of every existing key, and later passes put back a list edited by hand.
- Changed: the CronJob's description string and the `reconciliation` comment in `helm/agentbarn-api/values.yaml` name the model lists.
- Decided with the maintainer: `reconcile()` lives in `api/domains/agents/key_models.py`, with its tests in `test_agent_key_models.py`, though the plan's file list for this PR left them out. The RBAC brief's background-work list stays as it is: the sweep reads Agents unscoped through the same method the spend limit sweep uses, which the brief doesn't name either.
- Verification:
  - New in `tests/unit/test_organization_llm.py`, where the service takes `agent_key_models`: the pass calls `agent_key_models.reconcile()` right after `reconcile_key_budgets()`, and the unconfigured pass doesn't call it.
  - New in `test_agent_key_models.py`: a pass sets the lists of a live Agent and of one in another Organization and skips a deleted and a keyless Agent; a key whose list can't be set is logged by its Agent id and the next Agent still gets its list.
  - The tests failed before the change and pass after it, with the rest of both files (118). ruff, ruff format and `ty` pass, and `values.yaml` still parses.

### 2026-11-26 — AF-476 — PR 5

- Delivered: when LiteLLM rejects a decision's key or model, `DecisionService.decide` sets the Agent key's list with `key_models.sync_by_id`. If that changed the list, it asks once more and returns or raises that answer. If the list was already current, or setting it failed, it raises the original rejection; a failure is logged by Agent id. An Agent with no usable key is still refused without a call. So a `DECISION_MODELS` change reaches a key the first time that Agent's decision is rejected.
- Delivered: `PlaybookPipeline._run` sets the source Agent key's list with `key_models.sync_by_id` once it has conversations to read and before its first model call. A failure is logged by Agent id and the run goes on, so a changed Platform Playbook model reaches the key before the run uses it. A run with no conversations in its window touches neither LiteLLM nor the key.
- Changed: the `PlatformPlaybookService` docstring no longer says the key allows any model.
- Verification:
  - New in `test_decisions.py`: a rejection followed by a changed list asks again and answers; a list already current, or a `LiteLLMError` from `set_key_models`, raises the original rejection after one ask.
  - New in `test_playbook_pipeline.py`: the key's list is set once, before any model call, and the run succeeds; with `set_key_models` raising, the run still succeeds and makes its three model calls.
  - The two tests of the new calls failed before the change; the three that check what doesn't change passed, as they should. All five pass after it, with the no-key, no-conversations, exhausted-budget and model-and-key tests beside them (11). ruff, ruff format and `ty` pass.

### 2026-11-26 — AF-476 — PR 4

- Delivered: `AgentService._provision_and_start`, where every pod is created, sets the Agent key's list after the preflight return and before the first Kubernetes write, with `key_models.sync(agent, assembled.effective_model)`. Start, restart, managed update and its rollback, and the platform restart all go through it. A failure is recorded by `_start_agent_unchecked`: `500 PROVISIONING_FAILED`, the Agent `ERROR`, its Bots failed, and no Deployment created.
- Delivered: each assembled Bot is then synced with its own `effective_model`. A Bot whose list can't be set is recorded with `_record_provisioning_failure` and dropped before its ConfigMap and Secret are created, as a Bot whose resources fail to be created already is; the parent and the other Bots start. The parent's Service and Deployment are built with that Bot before the sync (`bot_slots`, `bot_ids`), as on that existing path; the Bot's volumes are `optional` (`builders/common.py`, `bot_volumes`).
- So a changed Organization default, a changed Agent model and a new platform default each reach the key at the next start, and a running pod's `running_model` stays listed until it stops.
- Verification:
  - New: a start sets the key's list once, with the started model and the platform models (`test_agents.py`); after an Organization default change, stop and start list the new default; a preflight doesn't set it; a `LiteLLMError` from `set_key_models` answers `500 PROVISIONING_FAILED` with the Agent `ERROR` and no `create_deployment` (`test_agent_provisioning_failures.py`); one Bot whose list can't be set ends `ERROR` while the parent and the other Bot run (`test_agent_bots.py`).
  - The four failed before the change; the preflight test passed, as it should. All five pass after it. A short regression of `test_agent_provisioning_failures.py` and the two existing Bot failure tests passes (14), as do ruff, ruff format and `ty`.

### 2026-11-26 — AF-476 — PR 3

- Delivered: `AgentService._create_agent`, the path for hiring an Agent and adding a Bot, creates the key with `models=self.key_models.models_for(agent)`: the new Agent's model, or its Organization's or the platform's default, cut as the runtimes cut it, with both decision models and the Playbook Extraction model.
- Changed: `AgentService` takes `AgentKeyModelService` as `key_models`, so `tests/unit/test_openrouter_client.py`, which builds it by hand, passes one too.
- Verification:
  - `test_create_agent_calls_litellm_generate_key` expects `models=`: `gpt-5-mini`, the test default `litellm/gpt-5-mini` cut, with `openrouter/openai/gpt-4.1-mini`, `openrouter/openai/gpt-6-luna-decisions` and `openrouter/typesafe/jev-1.14`.
  - New: a hire with `litellm/openrouter/openai/gpt-5-nano` lists `openrouter/openai/gpt-5-nano` with those three, and a Bot added with that model lists it on its own key.
  - The three failed before the change (the call had no `models`) and pass after it, as does `test_openrouter_client.py`. A short regression of the 11 hire tests in `test_agent_hire_provider_access.py` and the hire `503` test passes, as do ruff, ruff format and `ty`.

### 2026-11-26 — AF-476 — PR 2

- Delivered: `key_models(agent_models, platform_models)` in the new `api/domains/agents/key_models.py`. It cuts each Agent model's first segment as Hermes does (`builders/hermes.py`, `_hermes_config_core`), keeping a model with no `/` as it is, keeps platform models as they are, drops empty entries and returns the rest once each, sorted.
- Delivered: `AgentKeyModelService`, a leaf service like `AgentLlmBudgetService`:
  - `models_for(agent, starting_model=None)`: the Agent's `running_model`, its `model` or else `resolve_default_model` for its Organization, and the starting model, with every `config.decision_models` value and the Playbook Extraction model (`PlatformPlaybookRepository.read(config.playbook_default_model).model`);
  - `sync(agent, starting_model=None)` and `sync_by_id(agent_id)`: do nothing and return `False` while LiteLLM isn't configured; otherwise take the lock, read the Agent again, and, if it is live and has a key, pass `models_for` to `LiteLLMClient.set_key_models`, returning whether it wrote.
- Delivered: `AgentRepository.lock_key_models(session, agent_id)`, `pg_advisory_xact_lock(hashtext('agent-key-models:{agent_id}'))` as `agent-limit:{org}` is taken, and `with_key_models_lock(agent_id, callback)`, which opens a session, takes the lock, reads the live Agent, runs the callback with it (or `None`) and commits.
- Changed, filling in the plan: the callback is given the Agent read under the lock, and `sync` uses that row rather than the object it is passed. Computing from an object read before the lock would let a sweep that read an Agent before its restart write an older list, which is what the lock is for.
- Changed: `MockLiteLLMModule` answers `set_key_models` with `False`.
- Not yet: `reconcile()`, which the plan lists on this service, is tested in PR 6, and `key_models.py` isn't in PR 6's files. It is left for PR 6, to be raised there.
- Verification: the new `tests/unit/test_agent_key_models.py` (3 tests) and `tests/integration/test_agent_key_models.py` (10 tests) cover the Hermes cut with and without `/`, platform models kept, empty entries dropped, deduplicated and sorted; `models_for` for an explicit model, an Organization default, the platform default, a differing `running_model` and a starting model; `sync` using the stored Agent, `sync_by_id` returning what LiteLLM answered, a keyless Agent and an unconfigured LiteLLM skipped; and the lock refused to a second session under `lock_timeout` inside the callback and taken after it. Both files failed to import before the change; all 13 pass after it, as do ruff, ruff format and `ty`.

### 2026-11-25 — AF-476 — PR 1

- Delivered: `LiteLLMClient.generate_key` takes `models` and sends it to `/key/generate` only when given; without it the request is as before.
- Delivered: `LiteLLMClient.set_key_models(key, models)` reads the key's `models` from `/key/info`. When the sorted lists match, it writes nothing and returns `False`. Otherwise it posts `{"key", "models"}` to `/key/update`, reads the key again, and returns `True` once LiteLLM lists the new models. A failed or unapplied write raises `LiteLLMError` with no exception chain, so the key never reaches a traceback or log.
- Unchanged: no caller passes `models` or calls `set_key_models` yet.
- Verification:
  - New unit tests in `tests/unit/test_litellm_client.py`: `generate_key` with and without `models`, no write for the same list in another order, a write of only `key` and `models` read back, and a failed and an unapplied write raising without the key. Five failed before the change; the one without `models` passed, as it should.
  - New `tests/integration/test_agent_key_models_litellm_contract.py` against the pinned LiteLLM v1.108.6: a key created with `models=["openrouter/contract/other"]` gets `403` for `openrouter/contract/model`; after `set_key_models(key, ["openrouter/contract/model"])` returns `True`, the next request answers `200`; setting the same list again returns `False`. It failed before the change and passes after it.
  - Locally on Windows, the contract test ran with a pytest plugin outside the repository that publishes LiteLLM's port and points its database at `host.docker.internal`, because Docker Desktop's `--network host` can't reach the test database. The repository's harness is unchanged.
  - The `generate_key` tests in `tests/unit/test_organization_llm.py`, ruff, ruff format and `ty` pass.

### 2026-11-25 — AF-474 — provider access, review fixes for PR #413

- Fixed: the e2e mock's `intercept()` copied the connection list but not the connections in it. A saved Organizations change wrote its access onto the shared fixture, such as `ANTHROPIC_CONNECTION`. A later test in the same worker then read "Only 3" instead of "All organizations". `intercept()` now clones each connection it is given.
- Changed: the [domain events](../domain-events.md) invariant for Platform-scoped events contradicted `platform.llm_provider.organizations_changed`, which lists added and removed Organization ids. The invariant now spells out what the registry rejects: an Organization ID, an Actor or Subject with an Organization, a Membership Actor, a Subject other than a User or System, and a payload object with an `organization_id`. It names that event's bounded lists of plain ids as the one exception.
- Verification: the reviewer's command, with `--workers=1`, failed before the fix (1 passed, 1 failed, "Only 3"). After the fix, it and the other two tests that save Organizations pass, 4 of 4, in one worker. No API code changed.

### 2026-11-25 — AF-474 — provider access, PR 14

- Delivered: [`llm-providers.md`](../llm-providers.md) has a Provider Access section:
  - the four modes and where the rule lives;
  - that only OpenRouter's access is enforced yet, what an Organization without it can't do, and that it can't run Agents until Organizations can use other providers;
  - the in-use rule, for OpenRouter only;
  - the exclusive and shared lock, and that OpenRouter key saves and access changes make Organization-side writes wait;
  - that enforcement is in Agent Barn's API only, since Agent keys carry no model list.
  The connection section links to it. The UI section gains the card label, the Organizations dialog, the Add dialog's section, focus return and the toast.
- Changed, differing from the plan: the plan said OpenRouter key and model saves make writes wait. OpenRouter's models aren't saved (`PUT .../openrouter/models` answers `409`, `LlmProviderService._model_connection`). So the doc names key saves and access changes, the two writes that hold OpenRouter's lock exclusive.
- Changed: Current state marks AF-474 delivered, with the staging check still to do.
- Verification: each statement was checked against the source:
  - `llm_providers/access.py` and `lookup.py`;
  - `LlmProviderRepository.replace_organizations`, `_openrouter_uses`, `replace_key` and `_lock`;
  - the callers of `can_use`, `require_open` and `initial_allowed_models` in `agents`, `agent_settings`, `organizations`, `auth` and `users`;
  - `LiteLLMClient` key generation;
  - `_apply_organization_read_filters`.
  No code changed, so no tests ran.

### 2026-11-25 — AF-474 — provider access, PR 13

- Delivered: OpenRouter's key button is now a Manage menu with "Organizations" and "Replace key" (or "Save a key"), on both of its cards: in the grid, and under "Set by this deployment". It has no Models or Delete. The "Set by this deployment" card now shows the access label too.
- Delivered: the Add dialog has an Organizations section with the same four options and list as the Organizations dialog, starting on All organizations. A new connection is sent with `organization_access` and `organization_ids` only when another option is chosen, so the API's default `all` applies otherwise. The dialog scrolls when the list makes it taller than the window.
- Changed:
  - `ProviderCard` and `DeploymentProviderCard` take only `manage`; `onReplaceKey` is gone. `organizationsLabel` is exported from `provider-card.tsx` for the deployment card.
  - With your approval, outside the plan's file list:
    - `manage-provider-menu.tsx`: `onModels` and `onDelete` are optional, and their items are left out without them;
    - `provider-organizations-dialog.tsx` exports `useOrganizationAccess` and `OrganizationAccessFields`, which it and the Add dialog share.
  - [`llm-providers.md`](../llm-providers.md) says every card, OpenRouter's included, has only Manage, and lists each menu's items, as you asked.
  - The page object replaces `openDialogButton` and `deploymentKeyButton` with `openKeyDialog`, `openDeploymentKeyDialog`, `deploymentManageButton` and `keyAction`. The seven OpenRouter key tests go through Manage, and "OpenRouter has no Manage, only its key button" became the grid-card test below.
- Verification:
  - New e2e tests, which failed before the change:
    - OpenRouter's grid card has only Manage, offering Organizations and Replace key, whose dialog opens and gives focus back;
    - the "Set by this deployment" card has Manage too, shows "All organizations", and after saving No organizations shows "No organizations", with focus back on its Manage;
    - adding OpenAI open only to two ticked Organizations sends `only` and their ids, and its card shows "Only 2".
  - After the change, 21 tests of `platform-llm-providers.spec.ts` pass: the new ones, the OpenRouter key, Add, Manage and Organizations tests. `tsc --noEmit` and eslint on the touched files pass too.

### 2026-11-25 — AF-474 — provider access, PR 12

- Delivered: the Manage menu of every connection but OpenRouter has "Organizations", between Models and Replace key. It opens the new `provider-organizations-dialog.tsx`:
  - four options: All organizations, No organizations, All organizations except the ticked ones, and Only the ticked organizations;
  - for the last two, a list of Organizations to tick. It is searched (after a 300 ms pause in typing) and paged 12 at a time with "Show more", through `useInfiniteOrganizations`, and starts from the Organizations `GET .../{slug}/organizations` lists. A count says how many are ticked, including ones outside the current search;
  - Save sends `PUT .../{slug}/organizations`, with no Organizations for All or None. It shows the server's refusal, such as a `409` naming the Organizations still using the provider, as is, and keeps the dialog open;
  - on save, a toast says "{provider} organizations saved" and the card's label follows. Focus goes back to Manage whether the dialog is saved or closed, as with Models and Replace key.
- Changed, with your approval, outside the plan's file list: `web/tests/pages/data-support/platform-llm-provider-data-support.po.ts` gains `interceptOrganizations` and `platformOrganizations`. They mock the connection's Organizations and a searchable, paged `GET /platform/organizations`. The new tests are in `web/tests/e2e/platform-llm-providers.spec.ts`.
- Changed: three existing Manage menu tests expect "Organizations" in the menu.
- Verification:
  - New e2e tests, which failed before the change because the menu had no Organizations item:
    - limiting Anthropic to three ticked Organizations, with paging and search, then the save body, the toast, the card label and focus;
    - opening on a stored `all_except` with its ticked Organization, then saving No organizations;
    - a `409` shown as is, with focus back on Manage after Cancel.
  - After the change, these pass: those three tests, every Manage test, and the focus and Escape tests of `platform-llm-providers.spec.ts`. `tsc --noEmit` and eslint on the touched files pass too.

### 2026-11-24 — AF-474 — provider access, PR 11

- Delivered: in `web/src/features/llm-providers/`:
  - `schemas.ts` reads `organizationAccess` and `organizationCount` on every connection, and adds `LlmProviderOrganizationsSchema` (`GET`/`PUT .../{slug}/organizations`), `OrganizationsReplacement`, and `organizationAccess` and `organizationIds` on `NewLlmProviderConnection`;
  - the new `hooks/use-llm-provider-organizations.ts` reads a connection's access while `enabled` and replaces it, refreshing every provider query, so the card counts follow. Nothing calls it until PR 12;
  - `provider-card.tsx` shows "All organizations", "No organizations", "All except N" or "Only N" under the key. OpenRouter's "Set by this deployment" card (`deployment-provider-card.tsx`) doesn't show it yet; PR 13 changes that card.
- Changed: `useModels` (`web/src/features/agents/hooks/use-models.ts`) shows GLM 5.2 and GPT-5 mini only while the list loads or after a failed fetch, so an Organization with no models is offered none, as you asked after PR 6. With no models, the "Choose a specific model" option in the hire dialog and the Agent profile can't be selected, since it starts from the Organization default and there is none.
- Changed, differing from the plan:
  - The query key is feature-local (`[...llmProvidersKey.detail(slug), "organizations"]`), like `modelsKey`, and `web/src/shared/query-keys.ts` is unchanged, per `docs/guidelines/webapp.md`.
  - The fixtures are in `web/tests/pages/data-support/platform-llm-provider-data-support.po.ts`, not `data-support.po.ts`, as you approved: the providers spec mocks its routes there.
  - With your approval, `web/tests/e2e/settings-agent-defaults.spec.ts` gives three tests a model list: "naming the blast radius before changing the default" and "a saved default becomes the organization's own", which you approved, and "shows the reason when an allowed model cannot be removed", which has the same cause. They picked or removed "GPT-5 mini" from an empty models mock, which worked only through the old fallback.
- Verification:
  - New e2e tests: "each provider card says which Organizations may use it" in `platform-llm-providers.spec.ts`, and "offers no models when the Organization has none" in `hire-dialog.spec.ts`. Both failed before the change.
  - "hires on a specific model picked from the model menu" now mocks its own model list and passed before and after.
  - After the change, these pass: the targeted provider and hire-dialog tests, the card-grid and key-replacement provider tests, all 7 of `settings-agent-defaults.spec.ts`, `tsc --noEmit` and eslint on the touched files.

### 2026-11-24 — AF-474 — provider access, PR 10

- Delivered: every way an Organization is created seeds its allowlist with `LlmProviderAccessLookup.initial_allowed_models`: the platform default model while OpenRouter is `all` or `all_except`, and `[]` while it is `none` or `only`. The lookup runs in the creator's own session under the connection's shared lock, so a withdrawal can't commit in between. The five creators are:
  - `AuthService._create_signup_user_and_organization` (password sign-up), which gains the lookup as a field;
  - `GoogleSignInService._sign_up` and `_sign_up_without_free`, which gain it as a field;
  - `UserService.create_platform_user`, which reaches it through `auth_service.llm_provider_access`, so `tests/unit/test_service_edge_cases.py` and `test_user_service_more.py`, which build `UserService` by hand, are unchanged;
  - `OrganizationService.create_organization_for_current_user`, whose `in_transaction` callback now admits the trial (when it is one) and then seeds the allowlist. `organizations/repository.py` is unchanged.
- Changed: [`llm-providers.md`](../llm-providers.md) says what a new Organization starts with.
- Verification: the new `test_new_organization_provider_access.py` has 12 tests. Each creator is checked under `only` another Organization (empty allowlist) and `all_except` another Organization (seeded), and Organization creation both on and off a trial. `none` and `all` are left to `test_the_lookup_answers_from_the_stored_mode_and_list` from PR 2, which checks `initial_allowed_models` in all four modes; each creator's test shows only that it uses the lookup. The password sign-up is called through `AuthService.signup`, since `POST /auth/signup` answers `410`. The platform-user test relies on the suite's email guards in `api/tests/conftest.py`, as `test_platform_admin_operations.py` does.
  - Before the change, the 6 password and Google closed-mode tests failed (seeded where empty was expected).
  - After it, all 12 pass, as do `test_service_edge_cases.py`, `test_user_service_more.py`, ruff, ruff format and `ty`.
  - The runs took about 7 minutes, over the 5-minute budget: the first red run hit the 115-second limit, and each Google or tier setup takes about 15 seconds.

### 2026-11-24 — AF-474 — provider access, PR 9

- Delivered: `POST /api/v1/organizations/{organization_id}/agents` and `POST .../agents/{parent_id}/bots` answer `400` "This organization has no LLM provider. Ask a Platform Administrator." while OpenRouter is not open to the Organization.
- Delivered, the two checks in `AgentService._create_agent`, the path both take:
  - a pre-check with `LlmProviderAccessLookup.can_use`. It runs right after `agent.create` is checked, and for a Bot after `agent.update` on the Parent too. It runs before the model, template and Agent-limit checks and before any LiteLLM key is allocated, so a request that names a model gets this message, not the allowlist one;
  - `require_open`, through the new `in_transaction` callback of `AgentRepository.create_with_creator_access`. It runs in the insert's transaction after the Agent-limit check, so the shared lock holds until the commit. `ProviderNotOpen` becomes the same `400`, and the existing handler deletes the allocated key.
- Changed: the message is one constant, `NO_LLM_PROVIDER` in `llm_providers/access.py`, imported by `organizations/service.py`, `agent_settings/service.py` and `agents/service.py`, as you asked.
- Changed: the RBAC brief needs no change. Provider Access is not a Permission, and the refusal comes after authorization, as the brief's Tier rule asks of a refusal.
- Changed: [`llm-providers.md`](../llm-providers.md) says hiring enforces access too.
- Verification: the new `test_agent_hire_provider_access.py` has 11 tests:
  - `none`, `only` another Organization and `all_except` this one each refuse a hire, with and without a model, before a key is made and without storing an Agent;
  - `none` refuses a Bot the same way;
  - access withdrawn while the key is made refuses the hire under the lock, deletes that key and stores nothing;
  - `all`, `only` this Organization and `all_except` another each hire an Agent and add a Bot.
  The 8 refusals failed before the change; the other 3 passed. After it, all 11 pass. So do the hire key-release and allowlist tests in `test_agents.py`, the size race in `test_organization_agent_sizes.py`, one refusal each from PRs 7 and 8 and `test_openrouter_client.py`, as do ruff, ruff format and `ty`.

### 2026-11-24 — AF-474 — provider access, PR 8

- Delivered: `PUT /api/v1/organizations/{organization_id}/agent-settings` refuses a `default_model` with `400` "This organization has no LLM provider. Ask a Platform Administrator." while OpenRouter is not open to the Organization. Clearing the default (`null`), resaving the same default and the spend-limit setting are unchanged.
- Delivered, the two checks in `AgentSettingsService._update_default_model`:
  - a pre-check with `LlmProviderAccessLookup.can_use`, before the allowlist and catalogue checks;
  - `require_open`, run through the new `in_transaction` callback of `AgentSettingsRepository.set_default_model_with_event` and `_set_with_event`. It runs first in the write's session, so the shared lock holds until the commit; if it raises, nothing is written. A default whose access is withdrawn between the two checks is refused.
- Changed: `AgentSettingsService` takes `LlmProviderAccessLookup`; nothing builds it by hand. The message is defined again in `agent_settings/service.py`, next to the one in `organizations/service.py`.
- Changed: [`llm-providers.md`](../llm-providers.md) says the default save enforces access too.
- Changed: `agent_settings/repository.py` and `test_agent_settings.py` were checked out with CRLF line endings while the index holds LF. Saving them rewrote them as LF, so their diffs show only the changes.
- Verification: `test_agent_settings.py` gains 8 tests:
  - `none`, `only` another Organization and `all_except` this one each refuse a default without reading the catalogue, storing it or recording `organization.agent_settings.changed`;
  - without access, an Organization can clear its own default;
  - access withdrawn in the database while the catalogue is read still refuses the default;
  - `all`, `only` this Organization and `all_except` another each set the default as before, with one event.
  The 4 refusals failed before the change; the other 4 passed. After it, the 8 and four existing default tests (set, revert, the event, an unchanged resave) pass, as do ruff, ruff format and `ty`.

### 2026-11-24 — AF-474 — provider access, PR 7

- Delivered: `PATCH /api/v1/organizations/{organization_id}` refuses an `allowed_models` with entries with `400` "This organization has no LLM provider. Ask a Platform Administrator." while OpenRouter is not open to the Organization. The wording is mine, the hire wording the plan chose, so PRs 8 and 9 can say the same. An empty list, an explicit `null` and saves without `allowed_models` are unchanged.
- Delivered, the two checks in `OrganizationService.update_organization`:
  - a pre-check with `LlmProviderAccessLookup.can_use`, before the OpenRouter catalogue is read;
  - `require_open` in the save's own session after the allowlist checks, so the shared lock is held from just before the write until the commit, and not during the catalogue call. An Organization that loses access between the two checks is refused and nothing is stored.
- Changed: `OrganizationService` reaches the lookup through `agent_service.llm_provider_access`, as it already reaches OpenRouter through `agent_service.openrouter`. It gains no field, so `tests/unit/test_service_edge_cases.py`, which builds it by hand, is unchanged.
- Changed: [`llm-providers.md`](../llm-providers.md) says the allowlist save enforces access too. Each of PRs 7 to 10 updates that sentence, as you asked.
- Changed: `test_organization_update_models.py` was checked out with CRLF line endings while the index holds LF. Saving it rewrote it as LF, so its diff shows only the new tests.
- Verification: `test_organization_update_models.py` gains 8 tests:
  - `none`, `only` another Organization and `all_except` this one each refuse a save with an entry, without reading the catalogue, storing anything or recording `organization.model_allowlist.changed`;
  - without access, an Organization can empty its allowlist;
  - access withdrawn in the database while the catalogue is read still refuses the save;
  - `all`, `only` this Organization and `all_except` another each save as before, with one event.
  The 4 refusals failed before the change; the other 4 passed. After it, the 8, the orphaned-model and event tests, `test_service_edge_cases.py`, ruff, ruff format and `ty` pass.

### 2026-11-24 — AF-474 — provider access, PR 6

- Delivered: `GET /api/v1/organizations/{organization_id}/agents/models` answers `[]` while OpenRouter is not open to the Organization, with or without `catalog=true`, and with no default appended. `AgentService.list_models` asks `LlmProviderAccessLookup.can_use` without a lock, since it only reads, after the permission checks and before OpenRouter's catalogue is fetched, so a refused `catalog=true` is still `403`. With access, the answer is unchanged.
- Changed: `AgentService` takes `LlmProviderAccessLookup`, so `tests/unit/test_openrouter_client.py`, which builds it by hand, passes one too, as you asked. [`llm-providers.md`](../llm-providers.md) says only the model list enforces access so far, as you asked.
- Verification: `test_agents_models_catalog.py` gains 9 tests:
  - `none`, `only` another Organization and `all_except` this one each give `[]` in both modes, and the catalogue isn't fetched;
  - `all`, `only` this Organization and `all_except` another each give the allowlisted model with the default first, and the full catalogue with `catalog=true`.
  The 6 no-access cases failed before the change and the 3 with-access cases passed. All 11 tests in the file pass after it, as do `test_openrouter_client.py`, ruff, ruff format and `ty`.

### 2026-11-24 — AF-474 — provider access, PR 5

- Delivered: `POST /api/v1/platform/settings/llm-providers` takes `organization_access` (`all` unless sent) and `organization_ids`, for known providers and for Azure and Custom.
  - They follow the `PUT .../{slug}/organizations` rules, with the same `400` messages. A breach is refused after the slug and own-field checks and before the key is checked, so nothing is stored.
  - Unknown ids are checked before the key check and again under the connection's lock.
  - A deleted known provider brought back takes the access sent, and any rows it had are replaced.
  - Access other than `all` records `platform.llm_provider.organizations_changed` after `platform.llm_provider.created`, in the same transaction, as a change from `all` that adds every listed id. Access `all` records only `created`.
- Delivered: each connection in `GET .../llm-providers`, and the connection answered by `POST` and `PUT .../{slug}/key`, carries `organization_access` and `organization_count`, the number of Organizations it lists. The counts come from one grouped query (`LlmProviderRepository.organization_counts`).
- Changed: `DELETE .../{slug}` removes the connection's listed Organizations in the same transaction as its models.
- Changed: [`llm-providers.md`](../llm-providers.md) describes the `POST` fields, the list fields, the delete and the event on Add, and [`domain-events.md`](../domain-events.md) says an Add records the event, as you asked. `api/developer_docs/operations-v1.json` lists only methods, paths and operation ids, so it is unchanged.
- Verification:
  - `test_platform_llm_provider_organizations.py` gains 12 tests:
    - a default Add, with no access event;
    - an Add with `none`, `all_except` and `only`, each with its event;
    - each `400` on Add, with the key not checked and nothing stored;
    - a delete that removes the rows, then a revival with new access;
    - the list's access and count.
  - The whole-body list assertions in `test_platform_llm_providers.py` and `test_platform_llm_provider_connections.py` gain the two fields.
  - The new tests failed before the change and pass after it. A short regression of the two whole-body tests, a revival, the Add audit, the `PUT` refusals and `test_public_api_contract.py` passes, as do ruff, ruff format and `ty`.

### 2026-11-24 — AF-474 — provider access, PR 4

- Delivered: `GET` and `PUT /api/v1/platform/settings/llm-providers/{slug}/organizations`, for Platform Administrators only. A read-only Personal API Key may read but not replace.
  - `GET` answers `{organization_access, organizations: [{id, name}]}`, sorted by name.
  - `PUT` takes `{organization_access, organization_ids}` and answers the same body.
- Delivered, the `PUT` refusals:
  - `400`, each with a fixed message: an unknown mode, more than 1000 ids (`MAX_LISTED_ORGANIZATIONS`), ids with `all` or `none`, and an id that is malformed or names no Organization;
  - `404` for an unknown or deleted slug;
  - `409` for OpenRouter when an Organization that would lose access still uses it: a non-empty allowlist, its own default model, or any Agent with `deleted_at` unset (Bots and suspended Agents included). The message names up to 10 such Organizations by name, with what each uses, and counts the rest, for example "OpenRouter is still used by Beta Org (allowed models, its default model, 2 Agents) and 3 more organizations. Nothing was saved.". The wording and the order (by name) are mine.
- Delivered, the write: `LlmProviderRepository.replace_organizations` checks the ids, works out who loses access with `can_use` on the old and new access, and writes under the connection's exclusive lock in one transaction. `all` and `none` clear the listed rows. A change records the event, with each id list sorted, then cut to 20. A save that changes nothing records none, and a repeated id counts once.
- Changed: the connection row's `organization_access` is updated with `updated_at` set to itself. `BaseModel.updated_at` has an `onupdate` (`api/infrastructure/postgres/models.py`), and a column named in the `SET` clause doesn't get it, so the key's "Saved" time in the list doesn't move when access changes.
- Changed: [`llm-providers.md`](../llm-providers.md) lists both routes and the event. `api/developer_docs/operations-v1.json` lists both operations. [`domain-events.md`](../domain-events.md) now says the event is recorded, and the [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md) lists both routes, as you asked.
- Verification: the new `test_platform_llm_provider_organizations.py` (28 tests) covers:
  - an Organization owner and a read-only key;
  - the starting state;
  - a missing and a deleted slug;
  - `only` with two Organizations, with the body and the event;
  - `all`/`none` clearing the list;
  - added and removed ids;
  - no event when nothing changes;
  - 21 ids cut to 20;
  - each `400`;
  - each in-use rule, plus an Organization with only deleted Agents;
  - the 10-name cap;
  - widening access, and an unchanged Organization staying unchecked;
  - another connection never being in use;
  - the key's save time kept.
  A red run of four of them failed before the change; all 28 pass in two serial `-k` halves. `test_public_api_contract.py`, ruff, ruff format and `ty` pass.

### 2026-11-24 — AF-474 — provider access, PR 3

- Delivered: the Platform-scoped `platform.llm_provider.organizations_changed` event, version 1, projected by `security_audit.projection` and by no other handler. Its payload is:
  - the connection id and slug;
  - `previous_organization_access` and `organization_access`, each validated as an `OrganizationAccess`;
  - `added_count` and `removed_count`;
  - `added_organization_ids` and `removed_organization_ids`, Organization ids only, at most 20 each (`MAX_LISTED_ORGANIZATION_IDS`, the plan's number);
  - `organization_ids_truncated`;
  - the display names.
  It refuses any other field, so it can't carry an Organization's name or a key. Nothing emits it yet. [`domain-events.md`](../domain-events.md) describes it.
- Changed: the wiring test for the LLM provider events is renamed `test_the_llm_provider_events_reach_only_the_security_audit` and covers the new event.
- Verification: `test_domain_events.py` covers:
  - the fields;
  - another field;
  - each missing field;
  - an unknown mode;
  - a list over 20;
  - a non-UUID id;
  - a payload at its limits.
  `test_event_handler_registry_wiring.py` checks that the event reaches only the security audit. The 20 new cases failed before the change. Both files pass (106 tests), as do ruff, ruff format and `ty`.

### 2026-11-24 — AF-474 — provider access, PR 2

- Delivered: `can_use(mode, listed, organization_id)` in the new `api/domains/llm_providers/access.py`: `all` admits every Organization, `none` none, `all_except` those not listed and `only` those listed. An Organization not created yet (`None`) is in no list, so `all` and `all_except` admit it with no write. `ProviderNotOpen` is raised when access is refused.
- Delivered: `LlmProviderAccessLookup` in `lookup.py`, for the Organization-side PRs 6 to 10. `can_use(slug, organization_id)` reads without a lock, for pre-checks and model lists. `require_open(session, slug, organization_id)` raises `ProviderNotOpen`, and `initial_allowed_models(session, default)` returns `[default]` while OpenRouter is open to a new Organization, else `[]`. Both read in the caller's transaction after taking the connection's lock shared. A deleted or unknown connection is open to nobody.
- Changed: `LlmProviderRepository._lock(session, slug, *, shared=False)` takes `pg_advisory_xact_lock_shared` on the same key when `shared`, so the key is spelled once. A shared lock is held alongside other shared locks and conflicts only with the exclusive lock on that key (https://www.postgresql.org/docs/current/functions-admin.html#FUNCTIONS-ADVISORY-LOCKS). So Organization-side writes don't wait for each other but do wait for a withdrawal, and a withdrawal waits for them. Existing callers still take it exclusive. New `access` and `access_held` read the mode and whether the one Organization is listed.
- Verification: `tests/unit/test_llm_provider_access.py` covers the four modes × listed, unlisted and new. `tests/integration/test_llm_provider_access.py` covers the lookup for each mode, a deleted and an unknown connection, and the lock: two shared holders don't block, a shared request under `SET LOCAL lock_timeout` times out while the exclusive lock is held, and succeeds once it is released. Before the change both files failed to import; all 10 tests pass now. A regression run of the 5 exclusive-lock race and delete tests in `test_platform_llm_provider_connections.py` passes. ruff, ruff format and `ty` pass.

### 2026-11-24 — AF-474 — provider access, PR 1

- Delivered: migration `7847fc32d19c` adds `llm_provider_connection.organization_access`, a non-native string enum of `all`, `none`, `all_except` or `only` with the CHECK `ck_llm_provider_connection_organization_access_known` and `server_default` `all`, so every existing connection, OpenRouter included, stays open to all Organizations. It adds `llm_provider_connection_organization` (`connection_id`, `organization_id`), whose primary key is both columns and whose foreign keys both cascade, as `organization_agent_sizes` does, with an index on `organization_id` for the cascade from an Organization delete, since PostgreSQL does not index referencing columns itself (https://www.postgresql.org/docs/current/ddl-constraints.html#DDL-CONSTRAINTS-FK). `OrganizationAccess` and `LlmProviderConnectionOrganization` are in `api/domains/llm_providers/models.py`. [`llm-providers.md`](../llm-providers.md) describes both; `CONTEXT.md` defines Provider Access.
- Unchanged: `database_is_clean` (`api/tests/steps/database.py`). Its connection delete cascades to the listed Organizations, and its OpenRouter insert gets `all` from the server default.
- Release impact: the upgrade only adds; the downgrade drops the mode and every listed Organization.
- Verification: `test_llm_provider_connection_migration.py` covers existing connections (a live, a deleted and OpenRouter) becoming `all` with nothing listed, the default, each mode, unknown modes refused by the CHECK, a pair listed twice, an unknown connection or Organization, both cascades, the downgrade, and a reset that leaves OpenRouter at `all` with nothing listed. 13 of the 14 new or changed tests were run before the change and failed; the default test was not in that run. All 61 tests in the file pass in four `-k` batches. ruff, ruff format, `ty` and `make check-migrations` pass.

### 2026-11-24 — AF-447 — review follow-ups for slice 3 and the providers page

- Fixed: a key replacement that failed part-way left the routes it had already written on the new key while the database kept the old one, until a later save repaired them through the key fingerprint (review fixes 2). The API now rewrites the connection's routes with the stored key and base URL before answering `503`, best effort.
- Fixed: `LlmProviderCatalogue` asks for an uncompressed list and refuses a compressed one instead of inflating it, gives up on a listing after 30 seconds overall (`LIST_DEADLINE_SECONDS`), and reports a `429` as "{name} is limiting requests. Try again in a minute." instead of unreachable. Gemini's and xAI's `400` still refuses the key, since that is how both refuse an invalid one.
- Fixed: `env_key_last4` is `null` for an `OPENROUTER_API_KEY` of 8 characters or fewer, whose last four would show most of it.
- Fixed: the Models dialog read the provider's list again on every page refresh after it closed, and once more after each save. It now reads only while open and marks its lists stale on save. Focus returns to the card's Manage button when it closes, which is now a non-modal menu named "Manage {title}". Unnamed Azure deployments are labelled by position ("new deployment 3"), and a model stored at typed prices says "LiteLLM has a price for it" instead of "LiteLLM's price has changed".
- Fixed (found on a local stack with a real OpenRouter key): a Custom endpoint whose `/models` answers without a key, as OpenRouter's does, accepted any key, and a bad one was then written to every model route, whose calls failed `401`. `LlmProviderKeyChecker` now sends such an endpoint an empty chat request with the key: `401`/`403` refuses it, `400`/`422` accepts it, and nothing is generated.
- Fixed: the key dialog gave focus to the page after a real key check, which takes about a second with Save disabled; it now returns focus to Manage, as the Models dialog does.
- Fixed: at phone width, model ids and deployment names wrapped a few letters a line; the tables now scroll sideways instead.
- Documented: LiteLLM keeps serving a deleted route for about a second after the delete answers.
- Verification: new tests for each fix, and each guard mutated once to see its test fail. `test_platform_llm_provider_connections.py`, the catalogue unit tests, and all 59 tests in `web/tests/e2e/platform-llm-providers.spec.ts` pass. A click-through on a local stack (this API, LiteLLM v1.108.6, Postgres, the Next UI, real OpenRouter) added a Custom endpoint, listed 230 models, saved one at typed prices and billed a real call at exactly those prices.

### 2026-11-24 — AF-447 — slice 3, review fixes 2

- Fixed: a key replacement that failed part way left some routes on the new key, which was never stored, and a Models save did not rewrite them, because LiteLLM lists a route without its key and the save compared everything else. Each model route's `model_info` now carries `key_fingerprint`, the first 16 hex characters of its key's SHA-256, so the save rewrites a route left on another key.
- Changed: reconciling a connection's routes tells each write whether LiteLLM already lists the route, instead of `upsert_model_deployment` looking it up, so a write is one LiteLLM call instead of two while the connection's lock is held: 50 calls rather than about 100 for a 50-model key replacement.
- Changed: deleting a connection now says its models are removed with its key.
- Restored: `test_llm_provider_connection_migration.py`, removed in PR 2, as you asked; it passes unchanged. It now covers migration `bc817a73bb6d` too: the table starts empty, a typed and a LiteLLM-priced model are accepted with prices down to 1e-18, each check constraint refuses its row, a repeated model or one without its connection is refused, the model matches the migration, and the downgrade drops the table and keeps the connections.
- Verification: the connections, migration, LiteLLM client, deployment and domain event tests pass, as does the contract test against a real LiteLLM v1.108.6, which shows LiteLLM lists `key_fingerprint` back, so an unchanged save writes no route. `web/tests/e2e/platform-llm-providers.spec.ts` passes. New tests fail when the fingerprint is dropped, when `exists` is inverted, and when a migration check constraint is removed.

### 2026-11-23 — AF-447 — providers page layout, PR 4 follow-up

- Changed: "Manage" opens a dropdown menu instead of a dialog, as you chose, because the PR 4 dialog didn't match the rest of the app. Agent sizes (`agent-sizes-settings.tsx`), Tiers (`tiers-settings.tsx`) and workflow cards (`workflow-card.tsx`) put an item's actions in the shared `DropdownMenu`, and no other page uses a dialog that only lists actions. `manage-provider-menu.tsx` replaces `manage-provider-dialog.tsx`: the menu opens from the card's button with Models (while a key is saved), Replace key or Save a key, and Delete as a `destructive` item. Each item opens the same dialog as before. The card takes the menu as its `manage` slot, and the settings page no longer keeps Manage state.
- Verification: in `web/tests/e2e/platform-llm-providers.spec.ts`, the Manage tests now look for a menu and its items. They check that Manage has `aria-haspopup="menu"` and opens no dialog, that Delete is the destructive item, and that Manage still opens after a dialog it led to is closed. Three tests failed before the change. While the menu is open, Radix hides everything outside it from the accessibility tree (`hideOthers`, `@radix-ui/react-menu` `dist/index.mjs:137`; the dropdown is modal by default, `@radix-ui/react-dropdown-menu` `dist/index.mjs:31`). The test therefore checks the trigger's `aria-haspopup` before opening rather than its `aria-expanded` while open. The whole spec (51 tests) passes in four shards of two workers, and `tsc --noEmit` and eslint pass. A screenshot of the open menu matches the other Platform settings menus.

### 2026-11-23 — AF-447 — providers page layout, PR 4

- Delivered: the Manage dialog (`manage-provider-dialog.tsx`). Every connection's card but OpenRouter's has only "Manage", which opens "Manage {title}" with the card's subtitle and stacked actions: "Models" while a key is saved, "Replace key" ("Save a key" without one) and "Delete" in the error colour. Choosing one closes Manage and opens the existing models dialog, key dialog or delete confirmation. OpenRouter's card, in the grid or under "Set by this deployment", has only "Replace key" or "Save a key". The dialog's title, description, button style and Delete's colour are my choices, made without a mockup to check against.
- Fixed: since slice 3, the add, key and models dialogs were keyed by separate counters, so two of them could share a React key. After opening Models and then a key dialog, Cancel no longer closed the key dialog. The keys are now prefixed (`add-`, `key-`, `models-`).
- Changed: the page object opens Replace key, Delete and Models through Manage (`openReplaceKey`, `openDelete`, `openModels`) in place of the removed card-button locators.
- Verification: `web/tests/e2e/platform-llm-providers.spec.ts` now checks four things. A connected card has only "Manage", which lists Models, Replace key and Delete. Each action closes Manage and opens its own dialog. Manage offers Models on Anthropic, Azure and Custom connections. OpenRouter has only its key button. Before the change, 8 new or changed tests failed. The whole spec (51 tests) passes in four shards of two workers, and `tsc --noEmit` and eslint pass.

### 2026-11-23 — AF-447 — providers page layout, PR 3

- Delivered: the providers grid. "Providers · X of Y connected" heads cards three columns wide from `md` and one column on a phone: OpenRouter while `OPENROUTER_API_KEY` is unset; Google, Anthropic, OpenAI, xAI, DeepSeek, Fireworks and Novita, connected or not; each Azure and then each Custom connection; then an "Azure OpenAI" card with "Add key" and a dashed "Custom endpoint" card with "Add endpoint", always shown. Each card has an initials tile, its title and subtitle, and a dot with "Connected" (the masked key and "Saved" with the date) or "Not connected". Y counts OpenRouter while it is in the grid, the seven known providers and Azure; X counts those with a saved key; Custom counts in neither, as you chose.
- Changed: "Add provider" and its provider select are gone. "Add key" or "Add endpoint" on a card opens the add dialog for that provider, titled "Add {title}". Connected cards keep Models, Replace key and Delete until PR 4, as you chose, and show "Saved {date}" without who saved it, as you chose. OpenRouter's "Agents cannot call OpenRouter models until a key is saved." became "Not connected".
- Changed: `PROVIDER_TYPE_LABELS` holds the titles (Gemini is "Google", Azure "Azure OpenAI", Custom "Custom endpoint"), and `PROVIDER_SUBTITLES` and `PROVIDER_INITIALS` are new. `providerTitle()` in `utils.ts` names a connection by its title, or Azure and Custom by their own names, in the cards, the add, key, models and delete dialogs and the toasts, as you chose. Stored names are unchanged. "Set by this deployment" takes its subtitle and initials from the same constants.
- Verification: `web/tests/e2e/platform-llm-providers.spec.ts` covers the cards, their order, subtitles, statuses and add buttons, the count with and without OpenRouter in the grid, three columns on a desktop and one at 390px, adding from a card with no provider select, Google named on the card, in the dialogs and in toasts, and a deleted provider shown again as not connected. The 14 new or changed tests failed before the change. The whole spec (49 tests) passes in three shards of two workers, with `tsc --noEmit` and eslint.

### 2026-11-23 — AF-447 — providers page layout, PR 2

- Delivered: while `OPENROUTER_API_KEY` is set, OpenRouter's card leaves the list for a "Set by this deployment" section above it (`deployment-provider-card.tsx`). The card has an initials tile, the "Environment" badge, the subtitle "Models from many providers", `OPENROUTER_API_KEY` masked to `sk-*******` and its last four, any saved key with who changed it when, a status dot with "In use" (no saved key) or "Fallback" (a saved key), and "Save a key" or "Replace key". This is the layout you confirmed. Without the variable, the section isn't shown and OpenRouter stays the first card in the list.
- Changed: the two notes about `OPENROUTER_API_KEY` are gone from OpenRouter's list card; with the variable set, that card is no longer shown. Its no-key sentence, "Agents cannot call OpenRouter models until a key is saved.", stays until PR 3, as you chose. The `sk-*******` prefix moved to `constants.ts` so both cards share it, and the subtitle is a constant in the new card until PR 3 moves the subtitles to `constants.ts`, as you chose.
- Verification: `web/tests/e2e/platform-llm-providers.spec.ts` covers the section with no saved key (In use, Save a key, OpenRouter out of the list), saving a key from it (Fallback, Replace key), a saved key with the variable set (both keys, no note), and no section without the variable. The first three failed before the change. The whole spec passes in three shards of two workers, with `tsc --noEmit` and eslint.

### 2026-11-23 — AF-447 — providers page layout, PR 1

- Delivered: each connection in `GET /api/v1/platform/settings/llm-providers` has `env_key_last4`. On OpenRouter, while `OPENROUTER_API_KEY` is set, it holds the variable's last four characters as set, the value `OpenRouterKeyLookup.api_key()` falls back to; on every other connection, and while the variable is empty, it is `null`. The variable itself is never returned. As with `api_key_last4`, a key of four characters or fewer would be shown whole, as you chose.
- Verification: `test_platform_llm_provider_connections.py` checks the last four on OpenRouter only, `null` without the variable, and that no other field carries the end of the key; the two tests that compare OpenRouter's whole entry expect the new field.

### 2026-11-23 — AF-447 — slice 3, review fixes

- Fixed: reopening the Models dialog showed the models from the previous opening while its reads ran again, and both editors kept that first snapshot, so a model or Azure deployment another administrator saved in between was left unticked and saving removed it. `useLlmProviderModels` now reports loading until both reads made after the dialog mounts have answered (`isFetchedAfterMount`, true after a success or a failure: `@tanstack/query-core` 5.101.4 `src/queryObserver.ts:580-582`), so each editor starts from what the API holds now.
- Unchanged: `test_llm_provider_connection_migration.py`, removed in PR 2, stays removed, as you chose, against `docs/guidelines/testing.md`'s migration-coverage rule.
- Verification: `web/tests/e2e/platform-llm-providers.spec.ts` reopens the dialog after the stored models change, for a known provider and for Azure, and checks the newly stored model is shown and kept on save; both failed before the fix. The whole spec passes in two runs of two workers, with `tsc --noEmit` and eslint.

### 2026-11-23 — AF-447 — slice 3, PR 16 follow-up

- Delivered: "Select all priced" in the Models dialog of the known providers, as you asked. It ticks every model the filter shows that LiteLLM prices, in list order until 50 are ticked, and says how many the limit left unticked; models without a LiteLLM price and those already ticked are left alone, and the ticked models save as `"litellm"`. Custom doesn't show it, having no LiteLLM prices.
- Verification: `web/tests/e2e/platform-llm-providers.spec.ts` covers ticking only priced models and the saved body, the filter, the 50 limit and its note, and the button's absence on Custom; the whole spec passes, with `tsc --noEmit` and eslint.

### 2026-11-23 — AF-447 — slice 3, PR 16

- Delivered: "Models" on Azure and Custom cards too, every card but OpenRouter's while a key is saved. Custom models, and known-provider models LiteLLM has no price for, can be ticked with four prices typed per 1M tokens, shifted to per-token text; Save stays disabled until input and output are above 0 and cache 0 or more, with at most 12 digits and 12 decimal places. A stored model with typed prices shows them for editing and is sent as `"stored"` unless they change.
- Delivered: a stored model whose LiteLLM price changed shows LiteLLM's beside each differing price, compared as decimals, and "Use LiteLLM's price" makes the save send `"litellm"` for it, saved with the rest by "Save models", as you chose. The dialog re-reads prices each time it opens, so it has no Refresh button.
- Delivered: Azure's dialog lists deployments. "Add deployment" adds a named row, checked against `AZURE_DEPLOYMENT_PATTERN` and the other names; each row picks the model it runs from LiteLLM's Azure models or "Other (type prices)", and "Remove" leaves it out of the save. A saved deployment's name is fixed, as you chose. A new or changed model is sent as `"litellm"` with `runs_model`.
- Changed: the Models dialog is a shell over `listed-models-picker.tsx` and `azure-deployments-editor.tsx`, sharing `model-price-cells.tsx`, `runs-model-combobox.tsx` and `save-models-footer.tsx`; the price helpers moved to `utils.ts`.
- Verification: `web/tests/e2e/platform-llm-providers.spec.ts` covers typed prices for an unpriced and a Custom model with exact per-token bodies, a changed typed price, accepting a changed LiteLLM price, which cards have Models, and Azure adding, choosing a model, Other, bad and repeated names, a missing model, removing and accepting a changed price; the whole spec passes, with `tsc --noEmit` and eslint.
- Follow-up: PR 17, the feature doc for slice 3 delivered.

### 2026-11-23 — AF-447 — slice 3, PR 15

- Delivered: "Models" on the cards of Anthropic, OpenAI, Gemini, xAI, DeepSeek, Fireworks and Novita while a key is saved. Its dialog reads `model-catalogue` and `models`, lists the provider's models with a filter by id and their four prices per 1M tokens (a stored model's own, else LiteLLM's), shifted from the API's decimal strings as text rather than through floats. Stored models start ticked; a model without a LiteLLM price, and a 51st model, can't be ticked. "Save models" sends `"stored"` for a stored model and `"litellm"` for a new one, and a toast confirms it.
- Delivered: a stored model whose LiteLLM price changed says so, and a stored model the provider no longer lists is named apart as removed by saving, as you chose. A failed read shows the API's message with Retry; a refused save keeps the dialog open with the API's message, a `404` included.
- Changed: the delete confirmation's message helper is now `failureMessage` in `web/src/features/llm-providers/utils.ts`, shared with the dialog. The models' query keys extend the feature's `llmProvidersKey.detail(slug)`, so `web/src/shared/query-keys.ts` is unchanged.
- Verification: `web/tests/e2e/platform-llm-providers.spec.ts` covers ticking and saving with exact prices and body, unticking, an unpriced model, the filter, the 50 limit, a refused save, a refused read and its retry, a model no longer listed, and which cards have Models; the whole spec passes, with `tsc --noEmit` and eslint.
- Follow-up: PR 16 adds Azure deployments, typed prices and accepting a changed LiteLLM price.

### 2026-11-23 — AF-447 — slice 3, PR 14

- Delivered: `test_provider_model_routes_litellm_contract.py` saves Custom models through the API into the pinned LiteLLM v1.108.6, with the connections seeded directly so their base URL can be the loopback stub, and the provider's list and key check mocked. It shows that a route serves with its connection's key at its four stored prices rather than LiteLLM's, that a cache price set to 0 stays 0 after the route is updated, that an unchanged save writes no route, that a replaced key serves the next request, that a never-ticked, unknown or removed name is refused with `400` without reaching the provider, and that LiteLLM's price list keeps its own price.
- Found: two connections saving the same model keep their own `<slug>/<model_id>` routes, but a request for the raw string (`openai/gpt-4o`) is served by one of them with its key and price. LiteLLM also copies its own priority and flex rates, 1-hour cache-write rate and over-200k cache rates onto a route, so a priority-tier response is billed at LiteLLM's rates instead of the stored ones. Both are recorded in [`llm-providers.md`](../llm-providers.md#how-litellm-serves-and-bills-these-routes) and left for PR 17's known limits; fixing the inherited rates would change the route shape and needs its own PR.
- Changed: `api/tests/helpers/litellm_model_store.py`'s stub is now `ChatCompletionsStub`, recording each request's key and model and sending the reply a test sets, and the pinned LiteLLM runs with `LITELLM_LOCAL_MODEL_COST_MAP=true` as the chart and Compose do. `test_openrouter_route_litellm_contract.py` uses the new name.
- Verification: both new tests and `test_openrouter_route_litellm_contract.py` pass locally, one at a time.
- Follow-up: PR 15, the Models dialog.

### 2026-11-23 — AF-447 — slice 3, PR 13

- Delivered: Azure deployments through `PUT .../{slug}/models`. A deployment's name is its `model_id`, 1 to 64 characters of `[A-Za-z0-9._-]`, the plan's own rule since Microsoft states none. `"litellm"` takes `runs_model`, the model the deployment runs as LiteLLM's price list names it without `azure/` (`gpt-4o`, `eu/gpt-4o`), and prices it from that `azure/` chat entry, stored as its `litellm_price_key`. `"stored"` and typed prices work as for other providers. Fixed `422`s refuse a bad deployment name, `"litellm"` without `runs_model`, `runs_model` with another price or on another provider, and a `runs_model` with no chat price. The provider is never asked, since Azure lists no deployments for an `api-key`, so a deployment that doesn't exist fails only when its route is called.
- Delivered: for Azure, `GET .../{slug}/model-catalogue` lists every `azure/` chat entry in LiteLLM's price list, sorted, by the name without `azure/`, with `stored` when a deployment is priced from it and `prices_differ` when such a deployment stores other prices, as you chose (option A). At v1.108.6 the bundled list has 197 such entries with an input and output price above 0, 109 of them with a region part such as `eu/`; the longest name is 36 characters.
- Removed: the `409` "Azure deployments are added by name." from both routes.
- Verification: `test_platform_llm_provider_connections.py` covers an Azure save with `runs_model` and typed prices (rows, routes with `api_version` `v1`, the event), switching the model a deployment runs, each new refusal, `runs_model` on Anthropic, and the Azure catalogue; the provider is asked in none of them. [`llm-providers.md`](../llm-providers.md) has an Azure deployments section and the [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md) notes the Azure catalogue.
- Follow-up: PR 14 checks the routes against a real LiteLLM; PR 16's UI matches Azure deployments to catalogue entries by `litellm_price_key`.

### 2026-11-23 — AF-447 — slice 3, PR 12

- Delivered: `PUT /api/v1/platform/settings/llm-providers/{slug}/models`, for Platform Administrators only, refusing a read-only Personal API Key. It takes every model the connection should have, each with `price` `"litellm"` (LiteLLM's chat price as `model-catalogue` shows it), `"stored"` (keep the stored prices) or four typed per-token prices as decimal strings (`manual`), and answers with the stored models. A stored model left out is removed.
- Delivered: fixed `422`s, as slice 2's slug, name and base-URL rules have, for more than 50 models, a model twice, an id a model row can't hold, an unknown price choice, a typed price that is missing, not a number, 1,000,000 or more (which `NUMERIC(24,18)` can't hold) or with more than 18 decimal places, an input or output price of 0 or less, a negative cache price, `"stored"` for a model not stored, a model the provider doesn't list, and `"litellm"` for a model without a chat price. The checks are in the service, because `CredentialSafeRoute` turns every schema `422` into its generic key message (`api/domains/llm_providers/routes.py:21-30`). OpenRouter, Azure and a connection without a key are `409` before anything is read, and the provider's and LiteLLM's failures give `model-catalogue`'s statuses.
- Delivered: `LlmProviderRepository.replace_models` takes the connection's lock, refuses with `ConnectionChanged` (`409`) when the stored key ciphertext or base URL is no longer the one read before the provider's list was, or a model to keep is gone, then calls the service's callback with the models the connection will have before it writes the rows and stages the event in one transaction. A LiteLLM failure is `503` "The model proxy could not be updated. Your models were not changed." and stores nothing.
- Delivered: on a models save, a route is written only when LiteLLM lists it differently: its `model_name`, every `litellm_params` field sent but the key, and every `model_info` field must match. At v1.108.6 LiteLLM keeps a route as `LiteLLM_Params.model_validate(...)` then `to_json(exclude_none=True)` (`litellm/router.py:9697-9794`), whose params allow extra fields and have no validator that rewrites `model`, `api_base`, `api_version` or the prices (`litellm/types/router.py:589-675`), so prices come back as the floats sent; `/model/info` renames only team routes (`litellm/proxy/proxy_server.py:16906-16930`), pops `api_key` and masks only keys with no `cost` segment (`litellm/proxy/common_utils/openai_endpoint_utils.py:32`, `litellm/litellm_core_utils/sensitive_data_masker.py:50,90-91`). The key isn't listed, so a stale key on a route isn't seen; replacing a key still rewrites every route.
- Delivered: a new model's row id is `uuid5(connection id, model id)`, as the plan specified; PR 2 left it the default `uuid7`. A retried save writes the same route id.
- Delivered: `platform.llm_provider.models_changed` is recorded when a save adds, removes or reprices a model, a model being repriced when a price, its price source or its LiteLLM price key changes. Each id list is sorted, then cut to 20, with `model_ids_truncated` set when one was cut. A save that changes nothing stores nothing and records no event, though it still writes a route LiteLLM is missing.
- Delivered: the ADR [one LiteLLM route per provider model, with explicit prices](../../adr/2026-11-23-one-litellm-route-per-model-with-explicit-prices.md) records the agreed decision and the accepted DNS-rebinding risk; `docs/INDEX.md` routes it. Its LiteLLM citations were checked again in v1.108.6 on 2026-11-23.
- Changed: Custom connections save typed prices here, as you chose; PR 13 adds Azure deployments only.
- Verification: `test_platform_llm_provider_connections.py` covers an Organization owner, a read-only key, a save with each price choice (with the routes and the event), a removal, a repricing that writes only its route, a price source change that writes no route, a save that changes nothing, one that restores a missing route, ids cut to 20, every body rule, a model the provider or LiteLLM can't back, each provider failure, LiteLLM's price list failing, a LiteLLM failure part-way and its retry, a missing or deleted slug, OpenRouter, Azure and a keyless connection, a key replaced, a model removed and the connection deleted while the provider's list was read, and Custom. [`llm-providers.md`](../llm-providers.md), [`domain-events.md`](../domain-events.md), the [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md) and `api/developer_docs/operations-v1.json` describe the route.
- Follow-up: PR 13 adds Azure deployments; PR 14 checks the route comparison against a real LiteLLM.

### 2026-11-23 — AF-447 — slice 3, PR 11

- Delivered: `GET /api/v1/platform/settings/llm-providers/{slug}/model-catalogue`, for Platform Administrators only, a read-only Personal API Key included. It decrypts the stored key, lists the provider's models with `LlmProviderCatalogue` (a Custom connection at its base URL), reads LiteLLM's price list, and answers each listed id, sorted, with `stored`, `litellm_price_key`, the four per-token prices and `prices_differ`. Nothing is stored and no lock is taken.
- Delivered: prices fill in only from a price-list entry whose `mode` is `chat`, looked up under `litellm_price_key()`; Custom has no price key, so its models get none. Each price is rounded to 18 decimal places with ties away from zero, as Postgres rounds `numeric` ("rounds ties away from zero", https://www.postgresql.org/docs/current/datatype-numeric.html), so what is shown is what `NUMERIC(24,18)` would store. A cache price the list doesn't give is shown as the input price, as the plan stores it. `prices_differ` is true for a stored model with chat prices whose stored prices differ in any of the four, compared as decimals.
- Delivered: OpenRouter is `409` "OpenRouter's models are not stored.", Azure `409` "Azure deployments are added by name." (PR 13 changes this), and a connection without a key `409`, all before the provider is asked. The database allows a live connection without a key, but the API never makes one: adding stores a key, and deleting purges it only as it soft-deletes (`repository.py:174-179,225-227`). The provider refusing the stored key is `409`, since the stored key, not the request, is the conflict, and `docs/guidelines/code.md:46-51` keeps `422` for schema validation. No answer is `503`, and an unreadable list `502`, as for other upstream answers the API can't read (`agent_memory/view_client.py:51`, `custom_api/gateway.py:105`). LiteLLM's price list failing is `503`. Every message is fixed and carries no key.
- Changed: checked against v1.108.6's bundled list on 2026-11-23: no chat price rounds to 0 at 18 places, none lands on an exact tie, and none reaches 1,000,000 per token, which `NUMERIC(24,18)` can't hold.
- Changed: a stored model the provider no longer lists is not in the answer; `GET .../{slug}/models` has it, for PR 15's dialog to merge.
- Verification: `test_platform_llm_provider_connections.py` covers an Organization owner (`403`), no sign-in (`401`), a read-only key, the exact body (a chat model, a non-chat entry, an unknown id, a missing cache price, a tie rounded away from zero, a stored model matching and one differing, and a model stored only by another connection), a difference in each of the four prices, a Custom connection, each provider failure, LiteLLM failing, a missing or deleted slug, and OpenRouter, Azure and a keyless connection refused before the provider is asked. [`llm-providers.md`](../llm-providers.md) describes the listing, the [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md) and `api/developer_docs/operations-v1.json` list the route.
- Follow-up: PR 12 saves models, storing the prices this answer shows.

### 2026-11-23 — AF-447 — slice 3, PR 10

- Delivered: `GET /api/v1/platform/settings/llm-providers/{slug}/models` lists a connection's stored models by `model_id`, for Platform Administrators only; a read-only Personal API Key may read them. Each price is the stored `NUMERIC(24,18)` value as a fixed-point string with 18 places, so `0` is `"0.000000000000000000"`, not Pydantic's `"0E-18"`. An unknown or deleted slug is `404`; OpenRouter is `409` "OpenRouter's models are not stored.". [`llm-providers.md`](../llm-providers.md), the [RBAC brief](../rbac/IMPLEMENTATION-BRIEF.md) and `api/developer_docs/operations-v1.json` list the route.
- Verification: `test_platform_llm_provider_connections.py` covers an Organization owner (`403`), no sign-in (`401`), a read-only key, the exact body with another connection's model left out, a connection without models, a missing or deleted slug, and OpenRouter.
- Follow-up: PR 11 adds the provider's list with prices.

### 2026-11-23 — AF-447 — slice 2, Anthropic key check fix

- Fixed: `LlmProviderKeyChecker` now sends `anthropic-version: 2026-10-21` with an Anthropic key check, the version the catalogue sends (`ANTHROPIC_VERSION` in `api/infrastructure/llm_provider_catalogue/catalogue.py`). Anthropic's docs require the header on every request (https://platform.claude.com/docs/en/api/versioning). Found while checking those docs for PR 9; slice 2's live check sent only an obviously fake key, which Anthropic refused with `401`, so a valid key was never tried without the header. [`llm-providers.md`](../llm-providers.md) shows the header.

### 2026-11-23 — AF-447 — slice 3, PR 9

- Delivered: `LlmProviderCatalogue.list_models()` reads the paged lists:
  - Anthropic: `GET https://api.anthropic.com/v1/models?limit=1000` with `x-api-key` and `anthropic-version: 2026-10-21`; while `has_more` is true, the next page passes `after_id` set to `last_id`; every entry's `id` (https://platform.claude.com/docs/en/api/models/list, `limit` 1 to 1000);
  - Gemini: `GET https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000` with `x-goog-api-key`; `nextPageToken` becomes `pageToken`; only entries whose `supportedGenerationMethods` has `generateContent`, by `name` without `models/` (https://aistudio.google.com/api-reference/models/list-models, at most 1000 per page; https://aistudio.google.com/api-reference for the header);
  - Fireworks: `GET https://api.fireworks.ai/v1/accounts/fireworks/models?filter=supports_serverless=true&pageSize=200` with a Bearer key; `nextPageToken` becomes `pageToken`; only entries with a `conversationConfig`, which "If set, the Chat Completions API will be enabled for this model", by their full `name` (https://docs.fireworks.ai/api-reference/list-models, at most 200 per page; the filter is from https://docs.fireworks.ai/faq-new/models-inference/how-to-check-if-a-model-is-available-on-serverless).
- Delivered: a listing resolves and pins the host once for all its pages. It reads at most 5 pages, the 2 MiB cap applies to each page, and the 1,000-entry cap to the whole listing, counted before filtering. A sixth page, a `has_more` without a `last_id`, a page token that is not a string, or a page without its list is unreadable. `401` and `403` refuse the key, and Gemini's `400` too, as in the key checker; Anthropic's documented `400`s for an organization on hold or a removed key creator are unreachable, as there.
- Changed: Anthropic's docs now require `anthropic-version` on every request (https://platform.claude.com/docs/en/api/versioning), which slice 2's key checker does not send, and name `Authorization: Bearer` the primary auth with `x-api-key` a "legacy fallback, still supported" (https://platform.claude.com/docs/en/api/overview). The catalogue sends `x-api-key`, as the key checker does.
- Follow-up: PR 10 adds the stored models API; PR 11 calls the catalogue.

### 2026-11-23 — AF-447 — slice 3, PR 8

- Delivered: `LlmProviderCatalogue.list_models()` in the new `api/infrastructure/llm_provider_catalogue/` reads a provider's model list with the connection's key, each with a Bearer key and the ids under each entry's `id`:
  - OpenAI: `GET https://api.openai.com/v1/models`, list in `data` (https://developers.openai.com/api/reference/resources/models/methods/list);
  - xAI: `GET https://api.x.ai/v1/language-models`, list in `models`, "all chat and image understanding models" (https://docs.x.ai/developers/rest-api-reference/inference/models);
  - DeepSeek: `GET https://api.deepseek.com/models`, list in `data` (https://api-docs.deepseek.com/api/list-models);
  - Novita: `GET https://api.novita.ai/openai/v1/models`, list in `data` (https://docs.novita.ai/api-reference/model-apis-llm-list-models);
  - Custom: `GET {base_url}/models`, list in `data`, as slice 2's key check asks.
  None of those pages mentions paging.
- Delivered: the host is resolved in a worker pool and given 5 seconds, then the request is pinned to the checked public address (`public_http`), with no redirects and a 10-second timeout. The body is read up to 2 MiB once decoded, so a small compressed body can't decode into more, and the list up to 1,000 entries; both caps are ours. Ids a model row can't hold (more than 200 characters, or outside `[A-Za-z0-9._:/-]`) and entries without a string id are left out; the rest come back sorted, each once.
- Delivered: `401` and `403`, and xAI's `400`, raise `ProviderListRefused`; no answer, a non-public address, a redirect or another status `ProviderListUnreachable`; a body that is not a model list or is over a cap `ProviderListUnreadable`. Each message is fixed and none carries the key.
- Changed: checked on 2026-11-23 by sending an obviously fake key to `https://api.x.ai/v1/language-models`: it answered `400` `invalid-argument` ("Incorrect API key provided"), as `/v1/models` did in slice 2, and `401` with no key. xAI's docs say `401` (https://docs.x.ai/developers/debugging).
- Changed: Novita's list endpoint is now in its API reference, so the plan's known limit for it no longer holds; PR 17's feature doc leaves it out.
- Follow-up: PR 9 adds the paged lists; PR 11 uses the catalogue and describes it in [`llm-providers.md`](../llm-providers.md).

### 2026-11-20 — AF-447 — slice 3, PR 7

- Delivered: the Platform-scoped `platform.llm_provider.models_changed` event, version 1, projected by `security_audit.projection`. Its payload is the connection id, slug and provider type, the number of models added, removed and repriced, up to 20 ids of each, `model_ids_truncated`, and display names; it refuses any other field, so it can't carry a key or a price. [`domain-events.md`](../domain-events.md) describes it.
- Changed: the plan's 50 ids per list could not fit the 16 KB payload cap (`api/domains/events/registry.py:136-138`): at 200 characters an id costs 203 bytes of compact JSON, so three lists of 50 reach 30,450 bytes. At 20 per list, three full lists of 200-character ids with a 32-character slug and a 64-character name come to 12,559 bytes before the actor's name, which has no length limit, leaving it 3,825 bytes.
- Verification: `test_domain_events.py` covers the fields, a missing or extra field, a list over 20 ids, an id over 200 characters and a payload at every limit; `test_event_handler_registry_wiring.py` checks the event reaches only the security audit.
- Follow-up: PR 12 records the event when models are saved; it must cut each list to 20 ids and set `model_ids_truncated` when it does.

### 2026-11-20 — AF-447 — slice 3, PR 6

- Delivered: `LlmProviderRepository.replace_key` calls its callback under the connection's lock with the connection, already carrying the new base URL, and its models; `delete` calls its callback with the connection before it deletes the models, soft-deletes the connection and purges the key in one transaction. If the callback raises, nothing is stored or deleted.
- Delivered: replacing the key of any connection but OpenRouter lists LiteLLM's routes under the connection's prefix once, writes the route of each of its models with the new key and base URL, then removes the listed routes with no model. Deleting a connection removes every route under its prefix. A LiteLLM failure is `503`: "Your key was not changed." for a key, "Nothing was deleted." for a delete. A failure part-way leaves some routes on the new key while the old one is stored; saving the key again leaves one route per model. OpenRouter's key still goes to its one route. [`llm-providers.md`](../llm-providers.md) states the invariants.
- Changed: every route the connection should have is written on each key replacement, whether or not it changed.
- Verification: `test_platform_llm_provider_connections.py` seeds models and routes and covers a new key, a new Azure base URL, a failure part-way and its retry, a delete, a delete that LiteLLM fails, and a key replacement racing a delete; the OpenRouter route and another connection's route stay untouched.
- Follow-up: PR 12 writes only the routes that differ, comparing prices as floats (see PR 4), and adds the tests for a model save racing a delete or a key replacement.

### 2026-11-20 — AF-447 — slice 3, PR 5

- Delivered: `build_model_deployment` in `api/domains/llm_providers/litellm_deployments.py` turns a connection, one of its models and the connection's key into the LiteLLM route body: `model_name` `<slug>/<model_id>`, the provider's model string, the key, all four prices as floats, and `model_info` with the route id `agentbarn:model:<connection id>:<model row id>` and the background health check off, as the OpenRouter route has. OpenRouter and a model of another connection are refused. `model_route_prefix` gives the prefix `list_model_deployments` takes. [`llm-providers.md`](../llm-providers.md) lists each provider's route.
- Changed: DeepSeek routes send `api_base` `https://api.deepseek.com`, to which LiteLLM appends `/chat/completions`, in place of its default `https://api.deepseek.com/beta` (`llms/deepseek/chat/transformation.py:358-381` at v1.108.6). Novita routes send `https://api.novita.ai/openai` in place of LiteLLM's `https://api.novita.ai/v3/openai` (`litellm_core_utils/get_llm_provider_logic.py:854-856`). Azure routes send the stored resource endpoint with `api_version` `v1`, for which LiteLLM calls `{api_base}/openai/v1/` (`llms/azure/common_utils.py:552-580`); slice 2 checks Azure keys at `{base_url}/openai/v1/models`, so the stored base URL is that endpoint.

### 2026-11-20 — AF-447 — slice 3, PR 4

- Delivered: `LiteLLMClient.list_model_deployments(id_prefix)` asks LiteLLM's `GET /model/info` once with the master key and returns the routes whose `model_info.id` starts with the prefix. At v1.108.6 that call lists every route, database routes included, for a key with no model, team or agent limits (`proxy/proxy_server.py:16842-16861,17093-17096`), and strips `api_key` from each route's `litellm_params` (`proxy/common_utils/openai_endpoint_utils.py:32`). A failed request or a body without a `data` list raises `LiteLLMError` without the key, and nothing is logged.
- Follow-up: LiteLLM holds route prices as floats (`types/utils.py:3934-3939`), so `/model/info` returns the prices sent as floats, not the stored decimals. PR 6's reconcile compares them in the same form, or every route would look changed.

### 2026-11-20 — AF-447 — slice 3, PR 3

- Delivered: `LiteLLMClient.get_model_prices()` reads LiteLLM's built-in price list from `GET /public/litellm_model_cost_map?catalog_only=true`, which needs no key and leaves out entries LiteLLM registers for its routes (`proxy/public_endpoints/public_endpoints.py:498-512`, `proxy/_types.py:739` at v1.108.6). Each entry gives its key, `mode` and four per-token prices as exact decimals; an entry whose input or output price is missing, zero or not a number is left out, and a missing or negative cache price is unset. A failed request or a body that is not an object raises `LiteLLMError`.
- Delivered: `litellm_price_key()` gives the key a model is priced under: the bare id for OpenAI and Anthropic; `gemini/`, `xai/`, `deepseek/`, `fireworks_ai/`, `novita/` or `azure/` and the id for the rest, an Azure deployment using the model it runs; none for OpenRouter and Custom.
- Changed: checked against v1.108.6's bundled list, 3,090 entries give a price, 2,791 of them chat models. 13 chat entries of our providers are priced 0 and 6 have no price, so they get none here.
- Follow-up: 43 entries, 20 of them for our providers and mostly Novita, have prices with more than 18 decimal places, such as `0.000015000020000000002`, which `NUMERIC(24,18)` rounds. PR 11's service rounds list prices to 18 decimal places before it shows, stores or compares them; the client keeps LiteLLM's values as they are.

### 2026-11-18 — AF-447 — slice 3, PR 2

- Delivered: migration `bc817a73bb6d` adds `llm_provider_model` and `LlmProviderModel`: a connection's model once per connection, with four per-token `NUMERIC(24,18)` prices named as LiteLLM's route fields (`litellm/types/utils.py:3934-3939` at v1.108.6), a `price_source` of `litellm` or `manual`, and the `litellm_price_key` a `litellm` price was read under. The database refuses an input or output price of zero or less, a negative cache price, a malformed `model_id` and a model of no connection. [`llm-providers.md`](../llm-providers.md) has a Models section; `CONTEXT.md` defines LLM Provider Model.
- Changed: `database_is_clean` empties `llm_provider_model` before it resets the connections.
- Removed: `test_llm_provider_connection_migration.py`, the migration tests for slices 1 and 2.
- Release impact: the migration creates an empty table; its downgrade drops it with every model in it.
- Follow-up: PR 3 reads LiteLLM's price list.

### 2026-11-18 — AF-447 — slice 3, PR 1

- Changed: the LiteLLM chart and Compose set `LITELLM_LOCAL_MODEL_COST_MAP=true`. In v1.108.6 the image starts `litellm`, which otherwise downloads the price list from BerriAI's `main` branch at every start (`litellm/__init__.py:430-433,572`); with it, startup and scheduled or admin reloads use the list bundled in the image (`litellm_core_utils/get_model_cost_map.py:392,676`). LiteLLM chart 0.5.2.
- Changed: the LiteLLM egress NetworkPolicy was dropped from slice 3. Staging's tenant release `tenant-agent-farm-staging` installs `allow-all-egress` (`podSelector: {}`, `egress: [{}]`), and NetworkPolicies only add permissions, so a LiteLLM policy would restrict nothing. Public was not checked.
- Verification: `helm template` renders the env var on the LiteLLM container; `docker compose config` shows it on the `litellm` service.
- Follow-up: PR 2 adds the provider model schema.

### 2026-11-17 — AF-447 — slice 2, review fixes

- Fixed: a Novita key was accepted without being checked. Novita's `GET /openai/v1/models` answers `200` without authenticating, so any key passed. The checker now asks `GET https://api.novita.ai/v3/user`, which refuses a wrong key with `403` `INVALID_API_KEY`, the bad-key answer PR 2 recorded for Novita.
- Fixed: a wrong xAI key was reported as "could not be reached" (`503`) instead of "did not accept this key" (`422`). xAI's `GET /v1/models` refuses it with `400` `invalid-argument` ("Incorrect API key provided"), not the `401` in its docs, so xAI's `400` now refuses a key as Gemini's does. Nothing was stored either way.
- Changed: checked on 2026-11-17 by sending an obviously fake key to every check endpoint, never committed as a test. Novita `/v3/user` answered `403`; Anthropic, OpenAI, DeepSeek and Fireworks `401`; Gemini and xAI `400`; Novita's model list `200`. A real Novita or xAI key answering `200` is not checked yet. `test_llm_provider_key_checker.py` asks Novita at `/v3/user` and refuses xAI's `400`. [`llm-providers.md`](../llm-providers.md) says so, and that a Custom server whose `/models` does not check the key accepts any key.
- Changed: the PR 12 release-impact line said an API client calling `.../openrouter` gets `405`; it now says those routes never reached a release.

### 2026-11-17 — AF-447 — slice 2, provider list follow-up

- Changed: Platform Admin settings → LLM providers shows every connection, OpenRouter first, in one list with a card each, replacing the OpenRouter card and the **Other providers** card. "Add provider" sits above the cards, as "Add size" does in Agent sizes. An added provider, a saved key and a deleted connection are confirmed by a toast instead of a line inside a card. `provider-card.tsx` replaces `llm-provider-connection-list.tsx`, and `platform-llm-provider-settings.tsx` holds the add, key and delete dialogs. `platform-llm-providers.spec.ts` and its page object find cards in the provider list and check the toasts. [`llm-providers.md`](../llm-providers.md) describes the list.

### 2026-11-17 — AF-447 — slice 2, PR 13

- Delivered: slice 2 is complete. [`llm-providers.md`](../llm-providers.md) has a section on how each provider's key is checked, and its read-when, role and invariants cover every connection rather than OpenRouter alone.
- Changed: `docs/INDEX.md` routes `api/infrastructure/llm_provider_keys/` and key checking to the feature doc. `CONTEXT.md` is unchanged: its LLM Provider Connection definition already fits a connection to any provider.
- Follow-up: the demo of slices 1 and 2 on local k3d, then slice 3.

### 2026-11-17 — AF-447 — slice 2, PR 12

- Removed: `GET` and `PUT /api/v1/platform/settings/llm-providers/openrouter`, with `OpenRouterConnectionRead`, `OpenRouterKeyUpdate` and the service's `read_openrouter` and `replace_openrouter_key`. OpenRouter's key status is its entry in `GET /platform/settings/llm-providers`, and its key is replaced through `PUT .../openrouter/key`, which checks it with OpenRouter and writes the LiteLLM route first as before. Both old paths now answer `405`, because `DELETE .../{slug}` matches them, and reach nothing.
- Changed: `test_platform_llm_providers.py` reads OpenRouter's entry from the list and saves through `PUT .../openrouter/key`, and checks that the old paths change nothing. `test_openrouter_route_litellm_contract.py` saves through `PUT .../openrouter/key` and passes against LiteLLM. `operations-v1.json`, the RBAC brief and [`llm-providers.md`](../llm-providers.md) drop the two routes.
- Release impact: none for a released client. The two routes were added on 2026-11-16 and reached only `staging`, never `main` or a `vX.Y.Z` tag, and public deploys only from a tag. A call to them now gets `405`; the UI stopped calling them in PR 11. This holds only while this change reaches `staging` before the next release tag is cut from it.
- Follow-up: PR 13 brings the feature doc, `docs/INDEX.md` and this change log up to slice 2 delivered.

### 2026-11-17 — AF-447 — slice 2, PR 11

- Delivered: every card in Platform Admin settings → LLM providers has "Replace key" ("Save a key" while it has none), opening one dialog for any connection that sends `PUT /platform/settings/llm-providers/{slug}/key`. For Azure and Custom the dialog shows the stored base URL and sends a new one only when it was changed. Every card but OpenRouter's has "Delete", which sends `DELETE /platform/settings/llm-providers/{slug}` only after a confirmation; for Azure and Custom it says the slug can't be used again. A refused save or delete keeps its dialog open with the API's message; for a delete answered `404` that is the API's own text rather than the generic not-found message. A saved key's notice shows in its card, and an added or deleted provider's below the list.
- Changed: the OpenRouter card is built from the connection list and saves through `PUT .../openrouter/key`, so the UI no longer calls `GET` or `PUT .../openrouter`, and one failed read replaces the separate OpenRouter and list errors. `use-openrouter-connection.ts` and `openrouter-key-dialog.tsx` are removed; `useLlmProviderActions` holds the add, replace and delete mutations, each invalidating every LLM provider query, and `provider-key-dialog.tsx` replaces the OpenRouter dialog. `platform-llm-providers.spec.ts`, its page object and its data support mock only the list, `.../{slug}/key` and `DELETE .../{slug}`, and cover replacing keys, deleting and refusals. [`llm-providers.md`](../llm-providers.md) describes the cards.
- Follow-up: PR 12 removes the `/openrouter` routes from the API.

### 2026-11-17 — AF-447 — slice 2, PR 10

- Delivered: Platform Admin settings → LLM providers shows an **Other providers** card below OpenRouter. It lists each other live connection from `GET /platform/settings/llm-providers`, its key masked as `*******` plus the last four characters, who changed it when, and for Azure and Custom the provider and base URL. "Add provider" opens a dialog: a provider select offering the known providers not yet connected, Azure and Custom (never OpenRouter), a name, slug and base URL for Azure and Custom, and a password field for the key. It sends `POST /platform/settings/llm-providers`; a refusal keeps the dialog open with the API's message, and a missing provider or empty key is not sent. A failed list read can be retried on its own.
- Changed: `web/src/features/llm-providers/` gains the connection schema, `useLlmProviderConnections`, the list and the add dialog. Replacing the OpenRouter key now invalidates every LLM provider query. `platform-llm-providers.spec.ts`, its page object and its data support cover the list, adding a known provider and an Azure connection, and refusals. [`llm-providers.md`](../llm-providers.md) describes the card.
- Follow-up: PR 11 adds replacing keys and deleting connections to the UI.

### 2026-11-17 — AF-447 — slice 2, PR 9

- Delivered: `DELETE /api/v1/platform/settings/llm-providers/{slug}` deletes a connection and answers `204`. Under the per-slug advisory lock it sets `deleted_at`, purges the encrypted key and its last four characters, and records `platform.llm_provider.deleted` in the same transaction, with `key_purged` saying whether a key was stored. The row keeps its slug, name and base URL. OpenRouter is `409`, and an unknown or already deleted slug `404`. A read-only Personal API Key is refused. Afterwards a known provider can be added again, bringing the same row back, while an Azure or Custom slug stays refused, and the deleted connection's key can't be replaced. No LiteLLM route is removed, because only OpenRouter has one and it can't be deleted.
- Changed: `operations-v1.json`, the RBAC brief, [`llm-providers.md`](../llm-providers.md) and [`domain-events.md`](../domain-events.md) describe the route and that the event is now emitted.
- Follow-up: PR 10 adds the connection list and add dialog to the UI.

### 2026-11-17 — AF-447 — slice 2, PR 8

- Delivered: the Platform-scoped `platform.llm_provider.deleted` event, version 1, projected by `security_audit.projection` and by no other handler. Its payload is `connection_id`, `slug`, `provider_type`, `base_url` (null for a known provider), `key_purged` (whether a stored key was removed) and the actor and subject display names. Any other field is refused, so no part of the key can be added to it. Nothing emits it yet.
- Changed: [`domain-events.md`](../domain-events.md) describes the event.
- Follow-up: PR 9 emits it when a Platform Administrator deletes a connection.

### 2026-11-17 — AF-447 — slice 2, PR 7

- Delivered: `PUT /api/v1/platform/settings/llm-providers/{slug}/key` with `{api_key, base_url?}` replaces any live connection's key and answers with the connection. OpenRouter's key is checked by `OpenRouterClient.check_key` and written to the LiteLLM route before it is stored, as before. Any other key is checked by `LlmProviderKeyChecker` and only stored. An Azure or Custom key is checked at the new base URL when one is sent, which follows PR 6's rules and is stored with the key, else at the stored base URL. A base URL for any other provider is `422` before the key is checked. An unknown or deleted slug is `404`. A refused key or base URL is `422` and no answer `503`. Under the lock, a stored base URL that changed while the key was checked is `409`, even when a new one was sent, and a connection deleted meanwhile is `404`. In every refusal nothing is stored.
- Changed: `platform.llm_provider.changed` stays version 1 and gains optional `provider_type`, `previous_base_url` and `base_url`, so events recorded before them stay valid. The event registry stores every field, so `PUT .../openrouter` now records them too, with null base URLs; decided with the maintainer, `test_platform_llm_providers.py` expects them. `PUT .../openrouter` now runs through the same service method, so its `404` says "That connection does not exist."; its other answers are unchanged. `operations-v1.json`, the RBAC brief, [`llm-providers.md`](../llm-providers.md) and [`domain-events.md`](../domain-events.md) describe the route and the fields. `test_openrouter_route_litellm_contract.py` passes against LiteLLM.
- Follow-up: PR 8 registers the `platform.llm_provider.deleted` event.

### 2026-11-17 — AF-447 — slice 2, PR 6

- Delivered: `POST /api/v1/platform/settings/llm-providers` adds an Azure or Custom connection with `{provider_type, slug, name, base_url, api_key}`. The slug follows the slug pattern, is at most 32 characters and can't be any provider type's name. The name is trimmed, 1 to 64 characters. The base URL is a public HTTPS address of at most 2048 characters with no credentials, query or fragment, stored without a trailing `/`. Each broken rule is `422` with a fixed message that names the rule and never echoes the request. A slug used before, deleted connections included, is `409` before the key is checked and again under the lock; an Azure or Custom connection is never brought back. The key is checked at the base URL, then stored with `platform.llm_provider.created` carrying the base URL, and the API answers `201`. A known provider with a slug, name or base URL, or Azure or Custom without all three, gets the fixed `422`.
- Changed: `LlmProviderKeyChecker` raises `BaseUrlNotAnApi` when an Azure or Custom base URL answers with a redirect, a `404`, or a `200` whose `Content-Type` is not `application/json` or `+json`. Before, a redirect or `404` raised `LlmProviderUnreachable`, and any `200` accepted the key. The service turns it, and `BaseUrlNotPublic`, into `422`. Known providers are checked as before. The checker still reads only the status and headers, never the body. Decided with the maintainer: Azure and Custom take an admin-chosen name, and "not an API" is judged by status and content type. `LlmProviderRepository` gains `slug_used`, and its `add` takes the base URL. [`llm-providers.md`](../llm-providers.md) and the RBAC brief describe the request and its rules.
- Follow-up: PR 7 replaces any connection's key.

### 2026-11-17 — AF-447 — slice 2, PR 5

- Delivered: `POST /api/v1/platform/settings/llm-providers` with `{provider_type, api_key}` adds a known provider's connection, with its slug equal to the provider type and a fixed name. A provider already connected, or OpenRouter, is `409` before the key is checked. `LlmProviderKeyChecker` then checks the key: a refused key is `422` and no answer `503`, and nothing is stored. Under the per-slug advisory lock the API checks for a live connection again, then stores the encrypted key with `platform.llm_provider.created` in one transaction and answers `201` with the connection. A deleted connection with that slug is brought back with the same id, and the event says `revived: true`. No LiteLLM route is written. A read-only Personal API Key is refused, and Azure, Custom or a malformed request get the fixed `422`.
- Changed: `LlmProviderRepository.replace_key` shares the lock and event staging with the new `add`; its behaviour is unchanged, and `test_platform_llm_providers.py` and `test_openrouter_route_litellm_contract.py` pass. `operations-v1.json`, the RBAC brief, [`llm-providers.md`](../llm-providers.md) and [`domain-events.md`](../domain-events.md) describe the route and the event.
- Follow-up: PR 6 adds Azure and Custom connections.

### 2026-11-17 — AF-447 — slice 2, PR 4

- Delivered: the Platform-scoped `platform.llm_provider.created` event, version 1, projected by `security_audit.projection` and by no other handler. Its payload is `connection_id`, `slug`, `provider_type`, `base_url` (null for a known provider), `revived` (whether a deleted connection came back) and the actor and subject display names. Any other field is refused, so no part of the key can be added to it. Nothing emits it yet.
- Changed: [`domain-events.md`](../domain-events.md) describes the event.
- Follow-up: PR 5 emits it when a Platform Administrator adds a known provider.

### 2026-11-17 — AF-447 — slice 2, PR 3

- Delivered: `GET /api/v1/platform/settings/llm-providers`, for Platform Administrators only, lists the connections that are not deleted, OpenRouter first and then by name. Each item has `slug`, `name`, `provider_type`, `base_url`, `has_api_key`, `api_key_last4`, `updated_at`, `updated_by` and `env_key_configured`, never the key or its ciphertext. `updated_at` and `updated_by` are set only while a key is saved, as on the OpenRouter status. `env_key_configured` is true only for OpenRouter while `OPENROUTER_API_KEY` is set, so the UI keeps that warning once PR 12 removes `GET .../openrouter`.
- Changed: `operations-v1.json`, the RBAC brief and [`llm-providers.md`](../llm-providers.md) list the route.
- Follow-up: PR 4 registers the `platform.llm_provider.created` event.

### 2026-11-17 — AF-447 — slice 2, PR 2

- Delivered: `LlmProviderKeyChecker` in `api/infrastructure/llm_provider_keys/` asks a provider whether it accepts a key. It sends one `GET`, pinned to a checked public address, with redirects off and a 10-second timeout, and uses only the status code; it never reads the body. `200` accepts the key; `401` or `403` refuses it, and for Gemini so does `400`; any other answer, or none, raises `LlmProviderUnreachable`. An Azure or Custom base URL that is not a public HTTPS address raises `BaseUrlNotPublic` before any request. Error messages are fixed and never carry the key. OpenRouter keys are still checked by `OpenRouterClient.check_key`. Nothing calls the checker yet.
- Changed: each provider is checked at this endpoint, checked against its official docs on 2026-11-17:

  | Provider | Request | Key header | Bad-key answer in the docs |
  | --- | --- | --- | --- |
  | Anthropic | `GET https://api.anthropic.com/v1/models` | `x-api-key` | `401` `authentication_error`; `403` `permission_error` |
  | OpenAI | `GET https://api.openai.com/v1/models` | `Authorization: Bearer` | `401`; `403` is an unsupported country or region |
  | Gemini | `GET https://generativelanguage.googleapis.com/v1beta/models` | `x-goog-api-key` | `400` `INVALID_ARGUMENT` (`API_KEY_INVALID`); `403` for a wrong, blocked or leaked key |
  | xAI | `GET https://api.x.ai/v1/models` | `Authorization: Bearer` | `401` |
  | DeepSeek | `GET https://api.deepseek.com/models` | `Authorization: Bearer` | `401` |
  | Fireworks | `GET https://api.fireworks.ai/v1/accounts` | `Authorization: Bearer` | `401`, `403` (inference error codes; the accounts endpoint documents only `200`) |
  | Novita | `GET https://api.novita.ai/openai/v1/models` | `Authorization: Bearer` | `401` `FAILED_TO_AUTH`; `403` `INVALID_API_KEY` |
  | Azure | `GET {base_url}/openai/v1/models`, the base URL being the resource endpoint such as `https://<resource>.openai.azure.com` | `api-key` | Not documented |
  | Custom | `GET {base_url}/models` | `Authorization: Bearer` | — |

  Decided with the maintainer where the docs did not settle it: Fireworks uses the account list, because its model list needs an account id; Gemini's `400` refuses the key, because the request is a fixed `GET` with no body; an Azure base URL is the resource endpoint; and Novita's model list path follows its documented OpenAI-compatible base `https://api.novita.ai/openai`. Gemini's model list reference passes the key as a `key=` query parameter; the checker sends the `x-goog-api-key` header that Gemini's API key page documents for the same host, so the key stays out of the URL.
- Follow-up: PR 5 calls the checker when a known provider is added.

### 2026-11-17 — AF-447 — slice 2, PR 1

- Delivered: migration `91ad0093c626` adds the provider types `anthropic`, `openai`, `gemini`, `xai`, `deepseek`, `fireworks`, `novita`, `azure` and `custom`, and a nullable `base_url` column. Nothing reads or writes them yet.
- Changed: the database refuses a base URL on a known provider and its absence on Azure or Custom; a known provider whose slug is not its provider type; and an Azure or Custom slug that is any provider type's name. `ProviderType` and the model's checks follow, and the migration test compares the model with the head revision. [`llm-providers.md`](../llm-providers.md) lists the provider types and their slug and base URL rules.
- Release impact: the upgrade changes no rows. The downgrade deletes every connection that is not OpenRouter, deleted ones included, with their stored keys, then drops `base_url` and restores the OpenRouter-only check.
- Follow-up: PR 2 checks each provider's key before it is stored.

### 2026-11-16 — AF-447 — slice 1, PR 13

- Fixed: a replaced OpenRouter key kept serving the old key until LiteLLM restarted. PR 12's contract test caught it in CI. LiteLLM v1.96.2 never removed a wildcard route's replaced entry from its router; v1.101.0 does (BerriAI/litellm#39664).
- Changed: LiteLLM is pinned to v1.101.6 in the Helm values, Compose and both LiteLLM contract helpers. All six LiteLLM contract tests pass on it: the OpenRouter route test, the one-off spend limit tests and the memory budget tests. The endpoints, Prometheus metric names and config keys the platform uses are unchanged.
- Release impact: LiteLLM applies 24 new migrations to its own database when the new image starts. Pinning v1.96.2 again does not undo them.

### 2026-11-16 — AF-447 — slice 1, PR 12

- Delivered: `test_openrouter_route_litellm_contract.py` saves keys through the API against the pinned LiteLLM image running the repository's `docker/litellm/config.yaml`, with a stub in place of OpenRouter that records the key each request carries. It checks that `OPENROUTER_API_KEY` serves until a key is saved, a saved key outranks it, a replacement applies at once, the saved route survives a LiteLLM restart, and `/model/info` returns none of the keys. OpenRouter's key check stays mocked and the route's `api_base` points at the stub.
- Changed: `api/tests/helpers/litellm_model_store.py` starts that LiteLLM with its model store, salt key and own database, and restarts it.
- Follow-up: the test has not run to completion yet; CI is its first run. It uses host networking like the existing LiteLLM contract helper, which Docker Desktop on Windows does not provide.

### 2026-11-16 — AF-447 — slice 1, key display follow-up

- Changed: the OpenRouter card shows a saved key as `sk-*******` plus its last four characters instead of "Key ending in …". The API still returns only the last four characters; the prefix is fixed UI text. `platform-llm-providers.spec.ts` and [`llm-providers.md`](../llm-providers.md) follow.

### 2026-11-16 — AF-447 — slice 1, PR 11

- Delivered: slice 1 is complete. [`llm-providers.md`](../llm-providers.md) documents the LLM Provider Connection, its invariants, the LiteLLM routes, the API and UI, and the move off `OPENROUTER_API_KEY`; the [ADR](../../adr/2026-11-16-provider-keys-are-platform-data-synced-to-litellm.md) records why provider keys are platform data synced to LiteLLM.
- Changed: `docs/INDEX.md` routes the feature doc and this change log; `CONTEXT.md` defines LLM Provider Connection.
- Follow-up: the k3d demo and read-only LiteLLM checks listed under Current state.

### 2026-11-16 — AF-447 — slice 1, PR 10

- Delivered: Platform Admin settings has an LLM providers section (`?section=llm-providers`) with an OpenRouter card. It shows the key's last four characters and who changed it when, or that no key is saved and whether Agents are using `OPENROUTER_API_KEY` meanwhile. "Save a key" or "Replace key" opens a dialog with a password field; a refused or failed save keeps the dialog open with the API's message, and an empty key is not sent. While a key is saved and `OPENROUTER_API_KEY` is still set, the card says the secret can be deleted once every environment sharing it has a saved key.
- Changed: `web/tests/e2e/platform-llm-providers.spec.ts` with its page object and data support; the navigation spec counts nine settings sections.
- Follow-up: PR 11 adds the feature doc, the `docs/INDEX.md` route, the `CONTEXT.md` term and the ADR.

### 2026-11-16 — AF-447 — slice 1, PR 9

- Delivered: `OPENROUTER_API_KEY` is optional. Helmfile, the LiteLLM chart's Secret, `run.sh`, `k3d-up.sh` and the public deploy no longer require it; without it LiteLLM renders no config-file route.
- Changed: `operations.md` gains an OpenRouter key section with the order for moving each environment's key into Platform Admin settings before its secret is deleted; `.env.spec`, `.env.deploy.spec` and the README call the key optional. The API chart's values comment, the `OpenRouterCreditsUnknown` alert and the platform Costs page's credits warning point to the key saved in Platform Admin settings instead of only `OPENROUTER_API_KEY`.
- Follow-up: PR 10 adds the OpenRouter section to Platform Admin settings.

### 2026-11-16 — AF-447 — slice 1, PR 8

- Delivered: the platform credit balance, cost repair and the `agentbarn_openrouter_credits_remaining` metric read the key through `OpenRouterKeyLookup`: the saved key, else `OPENROUTER_API_KEY`. The metric polls again at once when the key changes instead of waiting out its cache, and reports `scrape_ok` 0 when the key cannot be read rather than failing `/metrics`.
- Changed: `key_source` is removed from the table (migration `22b93965859f` edited in place; it has not shipped), the status response and the `platform.llm_provider.changed` payload. Only a Platform Administrator sets the key, so it carried nothing.
- Follow-up: PR 9 makes `OPENROUTER_API_KEY` optional in deployment.

### 2026-11-16 — AF-447 — slice 1, PR 6

- Delivered: `PUT /api/v1/platform/settings/llm-providers/openrouter` replaces the key. OpenRouter checks it first (`GET /key`; 401 or 403 gives `422`, no answer gives `503`). Under a per-connection advisory lock, the API writes the `agentbarn:openrouter` LiteLLM route (`openrouter/*`, order 1) and only then stores the encrypted key with a `platform.llm_provider.changed` event. A LiteLLM failure gives `503`. Every failure leaves the stored key and the event log unchanged, and a refused or unchecked key never reaches LiteLLM. LiteLLM can still hold a key the database does not when it applied the write but the API saw a failure (a timeout after the write, or a failed commit afterwards).
- Changed: `OpenRouterClient.check_key`; a credential-safe route class whose `422` never echoes the body; `operations-v1.json`, the RBAC brief and `domain-events.md`.
- Follow-up: saving the key again re-applies it to LiteLLM, which repairs that mismatch.

### 2026-11-16 — AF-447 — slice 1, PR 5

- Delivered: `GET /api/v1/platform/settings/llm-providers/openrouter`, for Platform Administrators only, reports `has_api_key`, `api_key_last4`, `key_source`, `updated_at`, `updated_by` and `env_key_configured`, never the key. `OpenRouterKeyLookup.api_key()` returns the stored key, else `OPENROUTER_API_KEY`, else empty; nothing calls it yet.
- Changed: `operations-v1.json` and the RBAC brief list the route.
- Follow-up: PR 6 lets a Platform Administrator replace the key.

### 2026-11-16 — AF-447 — slice 1, PR 4

- Delivered: table `llm_provider_connection` (migration `22b93965859f`), seeded with the `openrouter` connection and no key. Nothing reads or writes it yet.
- Changed: the database refuses a slug that is taken (deleted connections included), malformed, or contains a slash; an unknown provider type or key source; and a key without its last four characters and source, or the reverse. The test reset re-seeds the row.
- Follow-up: PR 5 reads the row to report the key status.

### 2026-11-16 — AF-447 — slice 1, PR 3

- Delivered: `OpenRouterClient` no longer reads the key from Config. `get_credits` and `get_generation` take it per call, and the credit cache is held per key. The catalogue is fetched without a key; OpenRouter's `/models` returned the full catalogue unauthenticated when checked on 2026-11-16.
- Changed: `PlatformCostService` passes `Config.openrouter_api_key`; `CostSynchronizer` takes a required `openrouter_api_key` source, resolved once per healing run and wired to the same Config key.
- Follow-up: PR 8 resolves the stored key instead, and moves the credits metric in `api/core/metrics.py`, which calls OpenRouter itself rather than through this client.

### 2026-11-16 — AF-447 — slice 1, PR 2

- Delivered: LiteLLM's model store is on (`store_model_in_db: true`). The config-file `openrouter/*` route is at `order: 2` and is rendered only while `OPENROUTER_API_KEY` is set.
- Changed: new required `LITELLM_SALT_KEY`, kept in its own `litellm-salt` Secret that the API does not read; wired through Helmfile, both deploy workflows, Compose, `run.sh` and `k3d-up.sh`. LiteLLM chart 0.5.0.
- Follow-up: PR 3 passes the OpenRouter key to the client per call.

### 2026-11-16 — AF-447 — slice 1, PR 1

- Delivered: `LiteLLMClient.upsert_model_deployment` creates a route LiteLLM does not have (`/model/new`) and updates one it has (`/model/update`), looked up by `model_info.id`; `delete_model_deployment` removes a route and reports one that is already gone.
- Changed: failures raise `LiteLLMError` with a fixed message and no exception chain, so the provider key in the request body never reaches a log or traceback.
- Follow-up: PR 2 turns on LiteLLM's model store so these routes persist.
