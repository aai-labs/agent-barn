# Decisions

## Read when

Read before asking a decision model anything from a platform feature, changing which models answer, or changing how answers are checked or billed.

## Role in the system

A **Decision** is one call that asks a decision model a fixed set of typed questions about a piece of state and gets calibrated answers back, instead of free text. Platform features use it to classify or score anything about an Agent, such as whether an incoming message is worth replying to, whether its [conversation with other bots](../architecture/runtime-and-deployment.md#mention-gating) is still useful, or whether its spend is unusual (MDP-44), or about a platform resource, such as a built-in Template. The module knows nothing about its callers.

- `api/infrastructure/litellm/decisions.py` holds the question and answer types and the client. All provider wire format stays there, because OpenRouter's decisions route is alpha.
- `api/domains/decisions/` holds `DecisionService`, which picks the model and the key, and the Platform setting.

## Asking

`DecisionService.decide(agent_id, state, questions, timeout_seconds=60)` asks the Platform's decision model every question in one call and returns answers keyed like the questions. A caller on a busy request path passes a shorter `timeout_seconds`; it bounds each request to the model, so a rejected key's one retry can take it twice. A timeout is `unavailable`.

`DecisionService.decide_with_key(api_key, state, questions, timeout_seconds=60)` asks the same model about something no Agent owns and bills the LiteLLM key it is given. [Template Checks](templates-and-skills.md#template-checks) use it.

| Question | Answer |
| --- | --- |
| `YesNoQuestion(question, yes_means=None, no_means=None)` | `YesNoAnswer(probability)`: the probability of yes |
| `ChoiceQuestion(question, options={label: description})`, 2–255 options | `ChoiceAnswer(choice, confidence, probabilities)` keyed by label |
| `ScoreQuestion(question, levels=[lowest, …, highest])`, 2–10 distinct levels | `ScoreAnswer(score, level, confidence, probabilities)`: `score` is the probability-weighted level index from 0, `level` the nearest level, `probabilities` keyed by level |

The result also carries input and output tokens and `cost_usd` from LiteLLM (`None` when not reported). One call takes 1–128 questions. Questions outside these limits are a `ValueError` before any call.

**The caller decides what to send.** `state` (text, or a JSON object or list) goes to the model provider exactly as given; the module neither adds to it nor strips it. A caller may send content as is, such as a message to classify, or reduce records first to keep them away from the provider, e.g. to ratios, counts and z-scores. See [Data retention](#data-retention) for what the provider may keep.

## Models

- Platform Administrators choose the decision model at `GET/PUT /api/v1/platform/settings/decisions`, stored in `platform_decision_settings` as `{connection slug}/{model id}`, such as `openrouter/typesafe/jev-1.14` or `openai/gpt-6-luna`. Until they do, `DECISION_DEFAULT_MODEL` (default `openrouter/typesafe/jev-1.14`) answers. Migration `870d30e44441` turned the saved name into the slug it mapped to: by `DECISION_MODELS` when it is set while the migration runs, laid over the default map of `jev` to `openrouter/typesafe/jev-1.14` and `openai` to `openrouter/openai/gpt-6-luna-decisions`. A saved name neither map knows stops the upgrade with nothing written. Its downgrade turns a slug back into its name, one from `DECISION_MODELS` first, and any other model into `jev`.
- `GET .../models` lists `{value, label, connection}` options from the live connections with a key and platform features on ([LLM Providers](llm-providers.md#the-connection)), whatever their Provider Access: OpenRouter's decision models, read from its `GET /models?output_modalities=decisions` and cached like its catalogue, except ids `MODEL_ID_PATTERN` refuses, such as the `~` aliases; then the stored models of the other connections whose entry in LiteLLM's model map lists `/v1/decisions` in `supported_endpoints`. While OpenRouter's list or LiteLLM's map can't be read, their models are left out.
- `PUT` saves a listed model. It is refused with `422` "Choose one of the available decision models." for a model not listed, and with `503` "The model catalog is unavailable." while OpenRouter's list, for an OpenRouter model, or LiteLLM's map, for a stored one, can't be read. Under the settings lock it takes the model's connection lock shared and checks again: a connection no longer live with a key, with platform features off, or no longer storing the model is refused with `409` "{model} is no longer offered by {connection}. Nothing was saved.". A change and its Platform-scoped `platform.decision_model.changed` audit event commit together; saving the current choice records nothing.
- The read and the save carry `available`: true while the model's connection is live with a key and platform features on, and OpenRouter's decision list offers the model or, off OpenRouter, the connection stores it. While OpenRouter's list can't be read, an OpenRouter model counts as offered. The model in force holds its connection: the connection can't turn platform features off, drop the model or be deleted ([LLM Providers](llm-providers.md#provider-access)).
- Platform Settings → **Decisions** (`/dashboard/platform/settings?section=decisions`) holds the setting, in the model picker card shared with Agent Memory and Playbooks, which groups the models by connection; `web/src/features/decisions/` holds it. While `available` is false, an alert above the card says "Decisions are not running. {model}'s provider has no key, has platform features off, or no longer offers it. Choose another model.", `{model}` being the saved slug. When the models list has loaded and is empty, it says instead "Decisions are not running, and no provider offers decision models. Save an OpenRouter key, or turn on platform features for a provider whose stored models support decisions."

## Calls, billing and failures

- Calls go to LiteLLM's System One route (`POST /v1/systemone`) and from there through the LiteLLM route of the model's connection with the platform's key: OpenRouter's `openrouter/*` route, or a stored model's own route ([LLM Providers](llm-providers.md#litellm-routes)). They appear in spend logs and `cost_record` like any other model call. The route needs LiteLLM v1.104.3 or later. A decision through a stored model's route, and which of its prices LiteLLM bills, have not been tried live.
- `decide` is billed to the Agent's own LiteLLM key, as Playbook Extraction is, so it counts against the Agent's and its Organization's limits. A deleted Agent, or one without a usable key, is `key_or_model_rejected` without a call.
- `decide_with_key` is billed to the key the caller passes.
- An Agent key's model list includes the decision model in force, the saved one else `DECISION_DEFAULT_MODEL` ([LLM Providers](llm-providers.md#provider-access)). When LiteLLM rejects the key or model, the call sets the Agent key's list and, if that changed it, asks once more and returns or raises that answer. Otherwise it raises the rejection, and a failure to set the list is logged by Agent id. So a changed decision model reaches a key the first time that Agent's decision is rejected, or at the next LLM budget reconciliation.
- Failures raise `DecisionError` with the same categories as chat completions: `budget_exceeded`, `key_or_model_rejected`, `unavailable`, `bad_response`. The error never carries request or response content.
- Answers are untrusted. Every question must be answered, with the matching answer type, a choice from the offered set, probabilities and confidences in [0, 1] and a score within the scale; an answer to a question not asked or anything else malformed fails the whole call as `bad_response`.

## Data retention

OpenRouter accepts `provider: {data_collection: "deny", zdr: true}` on its decisions route, but LiteLLM (v1.108.6) builds the upstream request from the model, state and questions only and drops it. Data collection and zero data retention are therefore set on the OpenRouter account, where they apply to every request on the platform's key. With zero data retention enforced, OpenRouter serves `openai/gpt-6-luna-decisions` only through Azure.
