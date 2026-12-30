# Organizations can send their Agents' traffic through an egress proxy

Status: Accepted
Date: 2026-12-29
Origin: MDP-149, first ticket AF-611; maintainer decisions made while planning the epic
Partly supersedes: [Agent pods never hold provider credentials](2026-09-02-credential-gateway-egress-modes.md), for unrestricted internet access in Organizations that turn this on

Agents can reach any public address, some hold real tool credentials in their pod, and nothing stops or records traffic that does not pass the credential gateway. Agent Barn will run an egress proxy that identifies the calling Agent, records where it connects, and can refuse destinations nobody approved. Each Organization chooses whether to use it, and it is off by default, so Organizations that do not opt in see no change.

This was written before implementation. The [epic change log](../features/agent-egress/CHANGELOG.md) says what has been delivered.

## Decision

- **Three modes per Organization.** Off is the default. Watch records destinations. Enforce refuses unapproved ones. Owners and Admins choose, with no Tier limit. A change applies to each Agent at its next start.
- **Some connections are refused in Watch too.** An unknown caller, a caller that cannot be checked, and a private address are always refused.
- **Native chat is tunnelled, never decrypted, and its tokens stay in the pod.** Moving chat out of the runtimes broke buttons and interactivity before; [native runtime gateways](2026-09-16-native-runtime-gateways-for-chat-platforms.md) records that experience.
- **Only destinations are recorded.** Paths, queries, headers and content are never stored. History is kept for 90 days.
- **One module decides, and the proxy engine only moves bytes.** The engine is mitmproxy, embedded behind a thin adapter, so the rules can be tested without it.
- **No new setting has to be filled in by hand.** The chart and Compose defaults must be enough.

## Consequences

- The proxy is a new dependency for Agents in Watch and Enforce. If it stops, they lose internet access and native chat until it returns. It runs as one copy, and a deploy starts the new copy before stopping the old one. Open chats reconnect at each deploy.
- Agents are pointed at the proxy with proxy settings, which a program can ignore. Watch cannot see such a program. Enforce therefore also needs a NetworkPolicy that closes direct internet access, on a cluster that enforces policies. Where that is missing, the Agent still starts and is shown as not contained.
- The NetworkPolicy proposed in AF-565 refuses most private addresses, so it needs a rule that lets Agents reach the proxy.
- An Agent can still read its own native chat tokens and any credential that cannot be isolated. Data can still leave through an approved site, a chat message, a search query or a DNS lookup.
- A tunnel to an approved site on a shared network, such as a CDN, can hide a request to another site there.

## Verified at decision time

Trials on local k3d on 2026-12-29, with mitmproxy 12.3.2 and test code that is not part of this repository:

- A new connection took about 5 ms longer when tunnelled and 10 ms longer when decrypted. 200 WebSockets ran at once without a failure. Memory peaked at 107 MB.
- A WebSocket that exchanged a message every 15 seconds stayed open for 65 minutes.
- With direct internet access blocked, Slack worked through the proxy on both runtimes, and Discord and Telegram worked on OpenClaw. OpenClaw needed a patch before it downloaded Slack files through the proxy.
- The local cluster enforced a NetworkPolicy.

## Not verified at decision time

- Teams messages, WhatsApp messages on either runtime, and Discord and Telegram on Hermes.
- Whether staging and the public cluster enforce NetworkPolicies.
