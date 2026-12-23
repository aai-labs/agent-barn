# UI Architecture

## Read when

Read before changing route structure, authentication or organization providers, API calls, query keys, loading/error behavior, or Playwright coverage.

## Provider and routing boundaries

The web app is a single-page app built by Vite and routed by TanStack Router (`../../web/src/router.tsx`); production serves the built files from nginx (`../../web/nginx/default.conf.template`), which answers every unknown path with the app shell. The router owns the Query client: `router.tsx` puts it in the router context, where `beforeLoad` and `loader` reach it as `context.queryClient`, and provides it to components. The root route (`../../web/src/routes/__root.tsx`) composes `TooltipProvider` and, in development only, the Router and Query devtools.

Whether a page needs a session is decided by where its route file is, not by its path. Routes under `_app/` share the layout `../../web/src/routes/_app.tsx`, which resolves the current user and their Organizations before a page renders and sends an ended session to log in. Routes under `_auth/` are the signed-out pages and load no account. The Share Link page (`/s/{token}`) is not a route of this app: the API sends it and `../../web/src/share-entry.tsx` draws it; see [Shared Transcripts](../features/shared-transcripts.md).

Who may open a page is decided before it renders. `_app.tsx` reads the account in `beforeLoad` and hands it to the routes beneath as `context.user`; a guard is a `beforeLoad` that reads it and throws `redirect(...)`. `dashboard/platform/route.tsx` admits Platform admins only, for every Platform page at once; an Owner-and-Admin page uses `requireOrganizationManager` from `../../web/src/features/organizations/access.ts`. A guard that has to wait on the API (the dashboard root and onboarding, which ask where onboarding stands) is the route's `loader` instead, so the page's own waiting screen shows meanwhile: the router keeps the first waiting screen it paints for the whole load. Components still read the account from `useCurrentUser`, which follows its changes.

Route files under `../../web/src/routes/` are composition points: a page is a file named for its last path segment (`_app/dashboard/$orgId/tasks.tsx`; a folder that starts with `_` adds a layout and nothing to the address), `$name` is a path parameter, a path that also has pages beneath it is a folder whose own page is `index.tsx`, and `route.tsx` or a `_name.tsx` file is a layout. `../../web/src/routeTree.gen.ts` is written by the router plugin. A page (a route with no routes beneath it) remounts when its path parameters change (`defaultRemountDeps`), so per-thing component state never carries from one Agent or skill to the next; layouts stay mounted. A route that keeps state in the address declares it: its `validateSearch` is a Zod schema built from the pieces in `../../web/src/shared/search.ts`, with `stripSearchParams` leaving default values out of the address. Pages read it with `Route.useSearch()` or `getRouteApi(id).useSearch()` and change it with `navigate({ search: (prev) => ({ ...prev, ... }) })`; the schema checks the keys it names and leaves any other in the address. The address keeps plain text (`?thread=123&page=2`, a list as one comma-separated value): `router.tsx` replaces the router's JSON serialisation, and the schema pieces turn the text into typed values. The shell's panels, which render as soon as a navigation starts, read the address from `useLocation`, not from a page's route. Feature code links with `Link` from `../../web/src/shared/link.tsx`, the router's own link: `to`, `params` and `search` are checked against the route tree, and the target's code and loader start on hover, focus or touch. It never marks itself current (the router would mark every link at or above the address), so the caller passes `current`. Imperative navigation is the router's `useNavigate`. While a navigation loads, the address (`useLocation`) is already the new one but the old page is still mounted. Feature behavior belongs under `../../web/src/features/`; authentication behavior belongs in `../../web/src/auth/`; shared transport and query infrastructure belongs in `../../web/src/shared/`.

The active organization comes from `/dashboard/[orgId]`. Platform View lives under `/dashboard/platform` and has no active Organization. `OrganizationProvider` keeps remembered organization state only so `/dashboard` and the switcher can return to Organization View; org-scoped API hooks build `/api/v1/organizations/{organization_id}/...` URLs instead of mutating shared request headers. Inaccessible organization URLs redirect to an available fallback.

The welcome, password and onboarding pages compose the shared `SplitFrame` from
`web/src/components/split-frame.tsx`. Agent creation in onboarding reuses
`use-hire-agent-form.ts` with the dashboard hire dialog. Telegram QR codes are rendered
locally with `qrcode.react`; link tokens are not sent to an external QR service.
See [Trial onboarding](../features/trial-onboarding.md#flow) for the user flow.

## API and query invariants

- Normal application HTTP calls use the singleton exported from `../../web/src/shared/api`.
- The client sends cookies, transforms request keys to snake_case and response keys to camelCase, and surfaces `ApiError`. Request keys that contain `-`, or that are already UPPER_SNAKE (`/^[A-Z0-9_]+$/`, such as enum codes used as map keys), are sent unchanged.
- Important responses are validated with feature-local Zod schemas supplied by hooks.
- Query keys use the centralized factory in `../../web/src/shared/query-keys.ts` and feature-local key helpers.
- A query's key names everything its address is built from, the Organization included, so one Organization's data is never shown under another and an Organization switch clears nothing for safety. The lint rule `@tanstack/query/exhaustive-deps` (an error, set in `../../web/bunfig.toml`) checks it where the query function names its inputs directly; it does not see through a helper that builds the key or the address, so those are checked in review. A query keyed by an Agent's id is the one exception: the id is unique across Organizations, so its key carries no Organization, and it builds its address from a variable named `agentApiBase`, which the rule allows out of the key.
- `OrganizationProvider` still drops the `workflows` and `slack-workspaces` families on a genuine Organization switch, so returning to an Organization rereads what the person may currently do there.

Streaming is an explicit exception to the normal client flow. The agent log stream is read straight from the API by `../../web/src/features/agents/hooks/use-agent-log-stream.ts`; Dashboard Web Chat connects to its authenticated organization-scoped SSE route through `../../web/src/features/agents/hooks/use-web-chat.ts`. Each hook owns abort and bounded reconnection behavior. The shared API auth interceptor supplies and refreshes the bearer token before each raw streaming fetch and is forced after a 401, so the streaming exception does not bypass session recovery. Web Chat history is capped at the newest 500 messages and returned chronologically; the live stream advances by message ID and uses delivery-scoped reads for status signals, while frames upsert by message ID so delivery-status, `cancel_requested_at`, approval, or `error_message` changes update an existing message rather than creating duplicates. A command-approval prompt is converted to an assistant-ui `data` part named `approval`; `web-chat-approval.tsx` registers its renderer only for users whose Agent `allowed_actions` include `agent.update`, so a viewer sees the prompt text without buttons, and a click sends the choice with its `approval_id` and disables that approval's buttons unless the send fails. The additive `error_message` field carries the already-redacted terminal delivery summary; the UI tolerates its absence while an older API replica is still serving history. A processing message with `cancel_requested_at` is no longer treated as awaiting a reply while the runtime finishes its soft cancellation.

## Dashboard navigation

`../../web/src/routes/_app/dashboard/route.tsx` wraps every dashboard page in `AppShell` from `../../web/src/features/navigation/`.

- **Rail** (`nav-rail.tsx`): a dark column on the left listing the Organization's pages (Team, Usage, Workflows, Costs, KPIs, Members, Settings; Workflows with a badge counting approvals the viewer may decide; Costs, KPIs and Members only for those who manage the Organization). In Platform View it turns indigo and lists Platform's own areas (Overview, Users, Organizations, Agents, Spend, Catalog, Settings).
- **Path bar** (`path-bar.tsx`): along the top. Its first step switches Organization or enters Platform View (the only way in); inside an Agent the next step is the Agent, with a switcher that keeps the section you are on; on every Agent the step after it switches between the Parent Agent (shown as Main) and its Bots, and adds a Bot; then the way to the page, each step a link but the last: the rail destination and the panel's selected entries ("Settings / Agents", "Spend / Costs", "Settings / Agent Memory"), or inside an Agent its section ("Chat", "Agent settings / Profile"). Pages therefore carry no title that repeats the path; a settings section's own name is its page heading. Inside an Agent it also carries a chip with the Agent's status, runtime and model, the update notice, the lifecycle menu and Share. The account menu ends it.
  - Switching Agent carries only the parameters that name a place in the page (`tab`, `section`, `range`), never one Agent's thread or channel. The switcher's list is fetched when it first opens.
  - Switching Organization keeps the page you are on, except a page about one of the old Organization's things: an Agent and its sub-pages land on the new Organization's team, a skill or template on that settings tab (`organizationSwitchTarget`).
- **Panel** (`context-panel.tsx`): the sections of whatever the page belongs to — an Agent, its settings, Organization settings, or a Platform area with more than one page — and nothing on pages without sections. Overview contains the existing overview, Health, Resource Usage and Events. Agents contains Resource Usage and Specs. Platform settings sections appear directly in the Settings panel without grouping. Pages therefore have no tab rows or section sidebars of their own (`SettingsPageLayout` renders one section). On every Agent, an "Agent" group lists the pages that cover the whole pod and links them to the Parent Agent; every other section belongs to the Bot you are on.
- **Phones**: the rail becomes a bottom bar with More for the rest, the Organization switch, creating an Organization and the account; the panel becomes a sheet opened from the top bar, which on an Agent's Chat lists its chats above the sections.
- **Desktop or phone**: the shell switches by CSS at the `lg` breakpoint, so the first paint is already the right layout. Only controls that would otherwise exist twice wait for the width check (`useIsDesktop`): the Agent's lifecycle menu and Share, which the path bar carries on desktop and the Agent page on phones.

An Agent opens on its Overview (the About section, listed first; Chat is `?tab=chat`). On desktop the Agent page has no header of its own (the path bar names the Agent), the Overview card carries the Agent's avatar beside its blueprint, Chat and Conversations fill the page edge to edge (the `fill` frame) while the panel shows their thread or channel list with a link up to the Overview (the panel's content follows the route, so it never strands the list); the selected thread and channel stay in the URL (`?thread=`, `?channel=`). The live Logs keep the page's width and margins and grow to the window's height (the `tall` frame). Both are CSS, so an open conversation and its draft, or the log stream, survive the window crossing the breakpoint. The Agent's notices (`AgentNotices`: pending restart reasons, update outcome, failure, messaging setup) show above every section, full-page ones included, except that Chat leaves out the messaging setup card. Hiring starts from the Your team page.

The Agent page groups pending settings in a single notice, naming both models when a model switch is pending. Lifecycle managers can restart the pod. When a platform update is also available, users with both lifecycle and edit permission get **Update and apply changes** in that notice on desktop and mobile. This invokes the managed update with its normal backup and rollback. With only a platform update, the path bar offers it on desktop and the page banner offers it on mobile. See [Agent lifecycle](../features/agents.md).

Every page's width and margins come from the shell, not the page: `<main>` carries `.af-page`, and `usePageFrame` names the exceptions (an Agent's Chat and Conversations edge to edge, its Logs grown to the window's height, `/dashboard` itself unframed). The convention is in [`../guidelines/webapp.md`](../guidelines/webapp.md#dashboard-page-frame).

Section lists that navigation and its page both show come from one helper (`visibleAgentPageTabs`, `visibleAgentConfigurationSections`, `visibleOrganizationSettingsSections`, `PLATFORM_SETTINGS_SECTIONS`) so their Permission gates cannot drift. Navigation reads the current Agent, its health and its workflow capability from the query cache rather than fetching them, because it also renders where no Organization is active. It reads them through a cache subscription (`use-cached-agent.ts`), not as a query observer, so it never lends its options to the page's own refetch.

## Loading and errors

The root route and the dashboard route each carry an `errorComponent`. Client-owned query loading and follow-up failures remain inside feature components with inline retry UI. A hook error does not automatically reach a route error boundary.

A navigation never waits on a server: the route's code is already loaded by the time a link is clicked (it loads on hover, focus or touch), so routes carry no loading boundary of their own.

## Starting work early

Three things begin before the page that needs them renders. They only move work earlier; the page's own hooks still own each read and report its result.

- `../../web/index.html` starts the session refresh before the app's code loads, on every page that uses a session (not the signed-out pages, which end it), then the account read and the reads the address names (the Organization, and the team list or the Agent). `../../web/src/shared/api/early-refresh.ts` hands the refresh to the API client's first refresh and each read to the first matching GET, once each and, for reads, only in the page's first 15 seconds. One that did not succeed is ignored and the client sends the request itself, so only the client's own requests can end a session or surface an error. Keep the addresses in `index.html` identical to the ones the hooks build, or the early read is simply never used.
- A route `loader` may call `warm(context.queryClient, ...)` from `../../web/src/shared/query-client.ts` with the same query definition the page's hook uses (`organizationQuery`, `allAgentsQuery`, `agentQuery`, and for the chat tab `webChatThreadQuery` and `webChatHistoryQuery` through `warmPaged`). It runs on a link's hover and alongside the page's code on a navigation or reload, is never awaited, and never fails the route. A warmed definition sets `staleTime: WARM_STALE_MS` so the page mounting moments later does not ask again. Warm only reads every viewer of the page may make: a read gated by role stays in its hook.
- Warming a page ahead of a visit (`router.loadRouteChunk`) loads code only and asks the API nothing, because it names a page the person may never open. `../../web/src/main.tsx` fetches the code of the most-visited pages once the first page has loaded and the browser is idle.

## Testing

Playwright specs live in `../../web/tests/e2e/`. Selectors and interactions belong in page objects under `../../web/tests/pages/`; domain request interception and fixtures belong in shared data-support helpers. Assertions stay in specs.

Use `make lint-ui`, `make fmt-check-ui`, `make check-ui`, and relevant Playwright tests for changed behavior. Bun is the package manager and runs all three; Playwright runs on Node.js.

## Source map

| Concern                                    | Source                                                                                                            |
| ------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| Dashboard navigation shell                 | `../../web/src/features/navigation/`                                                                                     |
| Root providers                             | `../../web/src/routes/__root.tsx` (everything), `../../web/src/routes/_app.tsx` (signed-in pages: account and Organizations), `../../web/src/router.tsx` (the Query client)                                               |
| Current-user gate                          | `../../web/src/auth/providers/user-context-provider.tsx`                                                                 |
| Organization selection and cache isolation | `../../web/src/features/organizations/providers/organization-provider.tsx`                                               |
| API client and interceptors                | `../../web/src/shared/api/`                                                                                              |
| Query-key factory                          | `../../web/src/shared/query-keys.ts`                                                                                     |
| Route boundaries                           | `../../web/src/routes/__root.tsx`, `../../web/src/routes/_app/dashboard/route.tsx` |
| Router, app link                           | `../../web/src/router.tsx`, `../../web/src/shared/link.tsx`             |
| Production web server                      | `../../web/nginx/default.conf.template`, `../../web/Dockerfile` |
| SSE clients                                | `../../web/src/features/agents/hooks/use-agent-log-stream.ts`, `../../web/src/features/agents/hooks/use-web-chat.ts` |
| Playwright configuration and support       | `../../web/playwright.config.ts`, `../../web/tests/`                                                                            |

## Change impact

When adding a feature query, define its schema and centralized key, decide whether it is organization-scoped, and verify switch behavior. When changing page-blocking data, align route loading/error boundaries with component-owned retry behavior. When changing API contracts, update the corresponding Zod schemas, hooks, mocks, and Playwright expectations.

## Personal API Key settings

The account feature manages User-owned keys through the shared API client. The complete key appears only in local component state after creation; list responses return safe metadata. Key-list queries are account-scoped and refresh after creation or revocation. The web server forwards `/llms.txt` and `/llms-full.txt` to the Product API (the Vite dev server does the same).
