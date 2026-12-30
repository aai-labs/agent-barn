# Agent egress proxy

## Read when

Read before changing an Organization's Network Access Mode, what is recorded about where Agents connect, which connections are refused, the Network access settings page, or a runtime feature that connects to the internet on its own.

## Role in the system

An Organization can have its Agents reach the internet through the **egress proxy**, which identifies the calling Agent and records the host it connects to. It is off by default. Owners and Admins choose the **Network Access Mode** under **Settings → Network access**; no Tier limits it.

| Mode | What happens |
| --- | --- |
| Off | Agents connect directly and nothing is recorded. The pod gets no proxy settings and no token. |
| Watch | Agents connect through the proxy, and each host is recorded. Public hosts are never blocked. |

A third mode, Enforce, is planned and does not exist. The [change log](agent-egress/CHANGELOG.md) has the delivery state, and [the decision](../adr/2026-12-29-organizations-can-send-agent-traffic-through-an-egress-proxy.md) has the reasons.

How the proxy runs, how a pod is pointed at it and what the runtime images patch are in [runtime and deployment](../architecture/runtime-and-deployment.md#egress-proxy). Running it locally is in [operations](../guidelines/operations.md#local-egress-proxy).

## Authorization

- Reading the mode and the destinations needs `egress.read`, and changing the mode needs `egress.manage`. Only Owners and Admins hold them. See the [RBAC brief](rbac/IMPLEMENTATION-BRIEF.md).
- A change that alters the mode records `organization.network_access.changed` in the security audit log. See [domain events](domain-events.md).

## Changing the mode

- An Agent follows the mode from its next start. Nothing is restarted automatically. Settings lists the Agents that still need a restart, and **Restart all** stops and starts them from the browser, three at a time, through the ordinary Agent routes. Closing the page stops the ones still waiting.
- `GET /organizations/{organization_id}/network-access` lists the running Agents whose pod started in another mode, and the settings page links to each one.
- Bots run in their parent's pod, so they follow the mode the parent started in and are not listed themselves.

## What is recorded

One row per Agent, host, provider, route, outcome and hour, in `agent_egress_destination`, with a count and the first and last time. Paths, queries, headers and content are never stored.

- **Route.** `PROXY` is a connection the pod made. `GATEWAY` is a request the credential gateway made for the Agent, and names the integration as the provider.
- **Outcome.** `REFUSED` is a private address. Everything else recorded is `ALLOWED`.
- **When.** A destination is recorded when it is accepted, before the proxy connects, so a host that did not answer is listed too. An HTTPS tunnel counts once however many requests it carries; a plain HTTP request counts each time.
- **Whose.** A Bot's own connections are recorded under its parent, because they share a pod and its proxy token. A Bot's gateway requests are recorded under the Bot.
- **Failures.** A destination that cannot be recorded never stops the connection. `agentbarn_egress_recording_failures` counts them.

`GET /organizations/{organization_id}/network-access/destinations` returns the last 30 days for Agents that are not deleted, at most 500 entries, and sets `truncated` when it left some out.

Nothing deletes old rows yet. The decision is to keep 90 days of history; [AF-613](https://aai-labs.atlassian.net/browse/AF-613) adds the job that enforces it.

## What is refused

`EgressAuthority` (`../../api/domains/egress/authority.py`) decides. In Watch the proxy refuses only:

| Reason | Status |
| --- | --- |
| No token, or one that is not the Agent's current one | `407` |
| The caller could not be checked because the database did not answer | `503` |
| A host or port that is not valid | `400` |
| A name that does not resolve within 10 seconds | `502` |
| A private or internal address | `403` |

Of these, only a private address is recorded. The proxy connects to the address it checked, so a name cannot resolve to another one in between.

## Limits

- **A program can ignore the proxy settings.** It then connects directly and is not recorded. Watch is a record of what cooperates, not a boundary.
- **Agents depend on the proxy while they are in Watch.** If it stops, they lose internet access and native chat until it is back. The `EgressProxyDown` alert reports this. A deploy of the API replaces the proxy, and open chats reconnect.
- **Native chat is tunnelled and never decrypted**, and its tokens stay in the pod.
- **A quiet connection is closed after two hours.**
- **An Agent looks up at most 8 names at once**, its Bots included, and its other new connections wait. Lookups have their own threads (`../../api/domains/egress/lookups.py`), so one Agent opening dead names does not hold up the others. Several Agents doing it at the same time still can, until those lookups end.
- **Platform services stay direct**, so model calls, memory and the credential gateway are not listed.

## Change impact

- A runtime feature that opens its own connections must honour `HTTPS_PROXY` and `NO_PROXY`, or Watch does not see it. Check it in the real image.
- A gateway plugin that contacts a provider without `UpstreamForwarder` must name the host in `ServedResponse.contacted_host`.
- A new platform service that Agents call must be added to `NO_PROXY` in `../../api/domains/egress/pod_settings.py`, because the proxy refuses private addresses.

## Source map

| Concern | Path |
| --- | --- |
| Decisions, recording | `../../api/domains/egress/authority.py`, `../../api/domains/egress/repository.py` |
| Proxy process | `../../api/egress_main.py`, `../../api/domains/egress/proxy.py` |
| Settings and routes | `../../api/domains/egress/service.py`, `../../api/domains/egress/routes.py` |
| Pod settings | `../../api/domains/egress/pod_settings.py`, `../../api/domains/agents/service.py` |
| Settings page | `../../web/src/features/network-access/` |
| Tests | `../../api/tests/integration/test_agent_network_access.py`, `../../api/tests/integration/test_gateway_destinations.py`, `../../api/tests/unit/test_egress_proxy.py`, `../../web/tests/e2e/settings-network-access.spec.ts` |
