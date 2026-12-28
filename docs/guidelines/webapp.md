# Web app guidelines

## Project-defining frontend rules

- The web app is a client-rendered single-page app: Vite builds it and TanStack Router routes it. There is no web server of its own behind it, so nothing in `web/` runs on a server; a page reads data through the API. Do not add `"use client"` directives.
- Link with `Link` from `../../web/src/shared/link.tsx` and navigate with the router's `useNavigate`, naming the route: `to`, `params` and `search` are typed against the route tree, so a path that no route has does not compile. Do not build an app path as a string. A prop or a model that carries a destination is a `LinkTarget` built with `linkOptions`; spread it into `Link` or pass it to `navigate`. Destinations used from several features have a builder beside the feature that owns the page (`../../web/src/features/agents/links.ts`, `../../web/src/features/organizations/links.ts`, the skill and template `scope.ts` files). A path that arrives as text (a return path after log in) goes through `navigate({ href })`.
- `Link` never marks itself current; pass `current` to the one that is. Read path parameters with `Route.useParams()` in a route file and `useParams({ strict: false })` elsewhere, and the address with `useLocation`.
- Guard a page in its route, not in an effect: a `beforeLoad` that reads `context.user` and throws `redirect(...)`. Do not redirect from `useEffect` to keep someone out of a page.
- State kept in the address belongs to the route: add the key to the route's `validateSearch` schema (pieces in `../../web/src/shared/search.ts`), read it with `Route.useSearch()` or `getRouteApi(id).useSearch()`, and change it with `navigate({ search: (prev) => ({ ...prev, ... }) })`. Do not read `window.location.search` or build a query string by hand for a page of this app.
- Use the shared branded `ConfirmationDialog` from `../../web/src/components/confirmation-dialog.tsx` for every user confirmation, including publish, discard, destructive, and unsaved-change flows. Never use browser-native `window.confirm`, `window.alert`, or `alert()` in the UI.
- Use the shadcn `Select` primitives from `../../web/src/components/ui/select.tsx` for user-facing option selectors; do not add native `<select>` controls. Keep `SelectItem` elements inside a `SelectGroup`.

Read `../architecture/ui.md` before changing authentication, organization scoping, provider composition, query-cache isolation, or SSE behavior.

## Dashboard page frame

The dashboard shell frames every `/dashboard/**` page: its `<main>` carries the canonical
width and margins (`.af-page`). A page MUST NOT set its own width, horizontal margins or
page padding (no `af-page`, `max-w-[...] mx-auto`, `px-10 pt-9 pb-24` wrappers); it renders
its content and the frame does the rest. A page that needs a different frame on desktop
(edge to edge, or grown to the window's height) is named in `usePageFrame`
(`../../web/src/features/navigation/hooks/use-page-frame.ts`), which is the one place frames
are chosen.

On desktop the page column scrolls, not the window. A dashboard page MUST NOT scroll or
measure the window directly: it uses `scrollPageToTop`
(`../../web/src/features/navigation/page-scroll.ts`) instead of `window.scrollTo`, and
`usePageVirtualizer` (`../../web/src/features/navigation/hooks/use-page-virtualizer.ts`)
instead of `useWindowVirtualizer`. An IntersectionObserver that watches for content near the
screen passes `pageScrollRoot(element)` as its `root`. A sticky element inside a page is offset from the top of
the column, not the window.

## Accessibility

`bun lint` checks JSX against the `jsx-a11y` rules enabled in `../../web/bunfig.toml`, as
errors. A finding is fixed, not silenced, unless the rule cannot see what makes the markup
right (a role whose required attribute a Radix trigger or a component adds, a wrapper that
passes its children through), or the handler is a pointer shortcut for something a keyboard
already reaches (a backdrop that closes beside a Close button); then the line carries
`// eslint-disable-next-line <rule> -- <why>` with the reason. The rules left off by
choice are listed with their reasons beside the enabled ones in `bunfig.toml`. The rules
read a label whose text is an expression (`<label>{label}</label>`) as possibly holding
its control, so a shared field component that renders its label beside the control rather
than around it passes lint whether or not the label names anything. `FormField` in
`features/agents/components/hire-dialog-primitives.tsx` shows the pattern: given a function
as children it hands the one control the `id` its `<label htmlFor>` points at and the hint's
`aria-describedby`; given a field of several controls it renders a group named by the label.

## Feature structure

Use this baseline when the feature earns each part:

```text
web/src/features/<feature>/
  schemas.ts
  hooks/
    use-<feature>-query.ts
    use-<feature>-actions.ts
  components/
    <feature>-grid.tsx
  utils.ts
```

Optional additions include `providers/`, `stores/`, `constants.ts`, and a small barrel export. Route composition remains under `../../web/src/routes/`.

## Schemas and API boundaries

- Export a Zod schema and its inferred type from the same feature-local file.
- Avoid handwritten interfaces that duplicate schema-inferred API types.
- Route ordinary app HTTP calls through `../../web/src/shared/api`, reusing its
  snake_case/camelCase transformations; do not add ad hoc fetch wrappers or
  Axios instances.
- A request body that uses enum codes as map keys, such as
  `{ outcomeMinutes: { MESSAGE_SENT: 5 } }`, can pass them as-is: the request
  transform leaves UPPER_SNAKE keys unchanged (see `../architecture/ui.md`).
- Supply a Zod schema to the API client for important responses.
- Keep the SSE log proxy as an explicit streaming exception; do not generalize it into the normal request pattern.

## Queries and mutations

- Define keys through `../../web/src/shared/query-keys.ts` patterns and feature-local helpers.
- Add `enabled` guards when required IDs or context may be absent.
- Prefer `useInfiniteQuery` for progressive load-more behavior.
- Mutations MUST invalidate affected list and detail families.
- Hooks SHOULD return domain-oriented fields such as `agent`, `isLoadingAgent`, and `error` rather than leaking raw query objects unnecessarily.
- Determine whether new queries are organization-scoped. Include organization identity in the key or update the organization-switch isolation behavior described in `../architecture/ui.md`.

## Loading and errors

- A navigation needs no loading state of its own: a route's code loads when its link is hovered or touched, and the page's data waits belong to its components.
- Use a route's `errorComponent` when the page cannot render meaningfully after an initial page-blocking failure.
- Use local skeletons or loading states for component-owned initial work.
- Keep follow-up search, pagination, and refetch loading local after the page has rendered.
- Render inline errors with retry for component-owned failures.
- Distinguish authentication or permission failures when `ApiError` exposes that information.
- Use local `Suspense` boundaries for subtree waits.
- Reserve provider fallbacks for provider-owned hydration or context waits.

## React and state

- Avoid `useEffect` for derived render data.
- Put user-triggered workflows in handlers or mutation callbacks rather than effect chains.
- Keep server data in TanStack Query and client-only state in the appropriate local/provider/Zustand boundary.
- Preserve provider ordering and organization-header timing when changing protected route composition.

## Imports and naming

- Use `kebab-case` filenames.
- Use `PascalCase` for components and `use...` names for hooks.
- Order imports as external packages, `@/*` aliases, then relative imports.
- Prefer `@/*` aliases for internal imports.
- Reuse existing UI primitives before introducing new ones.
- Compose file attachment displays from `components/ui/attachment.tsx`, using the
  shadcn Attachment primitives for media, metadata, actions and upload state. The
  repository uses the `radix-nova` registry style; map registry imports to local
  UI components and utilities. Hide native file inputs behind labeled upload
  actions and preserve keyboard access to selection/removal controls.

## UI feature workflow

For a typical UI feature:

1. Add or update Zod schemas and inferred types.
2. Add or update centralized query keys. An Organization-scoped key MUST name its Organization (see `../architecture/ui.md`, API and query invariants).
3. Add query and mutation hooks through the shared API client.
4. Build feature components.
5. Compose them from a route file under `../../web/src/routes/` (a page is a file named for its last path segment, such as `dashboard/$orgId/tasks.tsx`; `$name` is a path parameter; only a path that also has pages beneath it uses a folder with `index.tsx`).
6. Add or update Playwright coverage using the guidance in
   [`testing.md`](testing.md#ui-and-browser-tests).
7. Run the applicable UI checks listed in
   [`testing.md`](testing.md#verification-commands).
8. Apply the version rules in [`operations.md`](operations.md#versioning-and-releases)
   only when release preparation is requested.

## Maintaining conventions

When a repeatable frontend convention changes, update this file once rather than copying the rule into feature docs. Feature docs under `../features/` own product invariants and boundaries, not generic React or query guidance.
