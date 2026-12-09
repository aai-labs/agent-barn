# Agent Webhooks accept a per-webhook bearer token

Status: Proposed
Date: 2026-12-09
Origin: Jira-triggered Agents design (ticket to be created)

Agent Webhooks only accepted requests signed with HMAC-SHA256 over the timestamp and raw body, with a 300-second window. Jira Automation's "Send web request" action can send custom headers and a JSON body but cannot compute an HMAC, and teams need their Agents pingable from Jira within seconds. An Agent Webhook therefore gets an authentication mode, fixed at creation: `signed` (the default, unchanged) or `token`, where the caller sends a per-webhook secret as `Authorization: Bearer <token>`.

## Decision

- The token is generic, not Jira-specific. Any caller that can set a header (Jira Automation, Zapier, n8n, Linear) can use it.
- It is issued, shown once, rotated and destroyed like the signing secret, under the same permissions (`agent.update` plus `agent.secret.manage`). It is encrypted at rest, scoped to one webhook and therefore one Agent, and compared in constant time.
- The token is stored in the existing `signing_secret_encrypted` column rather than a second one: each webhook has exactly one credential, and rotate and retire already handle it. The column is not renamed.
- A token starts with `abwh_`, so secret scanners can flag a leaked one.
- Token-mode requests must carry `event_id`, so a verbatim replay returns the original Webhook Invocation instead of starting another run.
- Ingress gains a per-webhook rate limit of 30 requests a minute, a constant, and webhook credential issue, rotation and retirement are recorded as Security Audit events. Both apply to both modes.
- The schema downgrade refuses while token-mode webhooks exist. Converting them silently would turn a bearer token into an HMAC key.

## Considered alternatives

- **A Forge app for Jira.** Deferred by the team. The token mode does not depend on it.
- **Verifying each provider's own webhook signature** (Jira's or GitHub's `X-Hub-Signature-256`). This would mean translating each provider's payload into a prompt in provider-specific code. Not proposed now. GitHub CI notifications can already compute the existing HMAC in a workflow and need neither.

## Consequences

- This weakens a documented invariant. In token mode the credential travels with every request, and no timestamp window bounds replay. A captured token allows new requests with any prompt until it is rotated. `event_id` deduplication covers verbatim replays only. Rotation, disabling, the rate limit, the Agent's spend limit and the audit trail bound the damage. The [Agent Webhooks contract](../features/agent-webhooks.md) owns the per-mode rules.
- Whoever can trigger the caller's rule (for Jira, anyone who can comment in the project unless the rule restricts it) can steer the Agent within its role and tools. Teams restrict this in their rule.
- Signed mode, its headers and contract version `1` are unchanged. Existing callers need no change.
- The mode cannot be switched in place. Moving a caller to the other mode means creating a new webhook and retiring the old one, so one secret is never used both as an HMAC key and as a bearer token.
- Rolling the schema back requires retiring and deleting token-mode webhooks first.

## Revisit when

- A Forge app or provider-native verification becomes available for the main callers. Token mode could then be restricted or retired.
- Webhook abuse or a leaked token shows that per-webhook limits are not enough.
