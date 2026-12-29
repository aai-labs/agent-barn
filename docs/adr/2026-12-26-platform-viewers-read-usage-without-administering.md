# Platform Viewers read usage without administering the platform

Status: Accepted
Date: 2026-12-26
Origin: owner request to give a sales teammate an internal page of cloud usage in dollars per user and per Organization

A sales teammate needs to read what each Organization spent, bought and has left, but Platform Privilege is the only platform authority, and it also changes settings, limits, Tiers, users and privileges. We add a second, read-only platform grant, **Platform Viewer** (`user.is_platform_viewer`), that reads the Platform Usage pages and nothing else. It exposes only [Platform Oversight Data](2026-07-30-platform-oversight-without-organization-access.md): Organization and user details, cost and credit aggregates, per-Agent and per-model spend, and each Organization's credit history without its payment references or who made each change.

## Considered alternatives

- **Make the teammate a Platform Administrator.** Rejected: that hands write authority over every platform setting and every user's privilege to someone who only needs to read.
- **A general read-only mode over every Platform page.** Rejected for now: each Platform page reads its own projection, and some (environment health, event deliveries, Agent resource usage) are operational data a sales role has no use for. Opening pages one by one keeps each exposure a deliberate classification decision, as the oversight ADR requires.
- **A role table or Permission catalog for platform authority.** Deferred: one boolean is enough for one read-only page; a catalog is worth building when a second platform role with a different page set appears.

## Consequences

- `require_platform_viewer()` admits a Platform Viewer or a Platform Administrator, and refuses every non-read method, so a write cannot be put behind it by mistake. Only routes listed in [Platform Usage](../features/platform-usage.md) use it; every other platform route stays on `require_platform_admin`.
- Only a Platform Administrator grants or revokes Platform Viewer, with a reason, audited as `platform.user_viewer.granted` / `.revoked`. Platform Viewer creates no Membership and adds nothing in Organization View.
- The web app's Platform route admits a Platform Viewer on the Usage page alone and sends them there from every other Platform page, matching the API.
- The pages show no per-user figures (a per-owner total was tried and removed, since it read as one person's spend). Spend is not recorded per person or per chat identity, and conversation content and chat-platform sender identities stay outside Platform Oversight Data; showing either would need its own decision.
