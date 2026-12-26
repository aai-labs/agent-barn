# Platform Usage

## Read when

Read before changing the Platform Usage pages (`/dashboard/platform/usage` and its
`/organizations`, `/organizations/{id}` and `/users` pages), their reads
(`GET /platform/usage`, `GET /platform/usage/monthly`,
`GET /platform/usage/organizations/{id}`), their figures, or the Platform Viewer who may
read them.

## Role in the system

Platform Usage answers, across every Organization of this deployment, what each spent on
models, what credit it bought and paid for, and what it has left, plus what the
Organizations each user owns spent. It is for Platform Administrators and for **Platform
Viewers**, who read this page and nothing else on the platform
([ADR](../adr/2026-12-26-platform-viewers-read-usage-without-administering.md)).

Each deployment has its own database, so the page covers that deployment's Organizations
only: on the hosted cloud, cloud tenants; a self-hosted installation's spend is not here.

## Invariants

- **Read-only, and only aggregates.** The read uses Organization and user details, cost
  records and the credit ledger: [Platform Oversight Data](../../CONTEXT.md). It reads
  no conversation, message, sender, channel or session.
- **Spend is the Costs record.** Spend and calls come from `cost_record`, every status
  counted, the way the [Costs](costs.md) pages count them. The period's figures and the
  lifetime total are one pass over the table; the period is the
  [stats window](../../api/domains/platform_admin/models.py) (`period`, or `from_date`
  and `to_date`), and the UI offers this UTC calendar month (the default), the last 30
  days, and custom dates.
- **The unattributed bucket stays apart.** Calls no Organization could be named for are
  reported on their own and counted in the platform total, so the rows add up.
- **An Organization deleted since it spent keeps its row**, under the name its cost
  records captured, with no owner, credit or balance (`exists: false`).
- **Credit bought** is the sum of its `purchase` Credit Grants. Trial credit, a Tier's
  credit, allowances and adjustments are not bought.
- **Amount paid** is `amount_paid_usd` on its purchases, less the money behind credit
  refunds and chargebacks took back. Those grants record credit, not money, so the money
  is that credit at the Organization's average price per credit dollar (exact when its
  purchases carried the same fee). Credit the payment provider gave back (a failed
  refund, a reinstated dispute: an adjustment with a payment reference) counts as paid
  again. Subscription payments are not in the ledger and are not included.
- **Balance** is the Billing page's: the ceiling (the ledger's sum) less the team's
  observed spend and what the team doesn't count (legacy memory and healed spend,
  `MemoryBudgetAccounting.spend_outside_team`, read for every Organization at once by
  `spend_outside_team_on_credit`). It is shown only for Organizations on credit whose
  spend has been observed; the combined balance sums those, an overdrawn Organization's
  negative balance included.
- **Per-user figures are owned Organizations' spend.** A user's row is every
  Organization they own (the `OWNER` Membership) and what those spent. Spend is not
  recorded per person ([Costs](costs.md#known-gaps)), and the page says so.
- **Who may read it.** `GET /platform/usage`, `GET /platform/usage/monthly` and
  `GET /platform/usage/organizations/{id}` use `require_platform_viewer`: a Platform
  Viewer or a Platform Administrator, with a user session or Personal API Key, and a
  read only. Every other platform route keeps `require_platform_admin`, so a Platform
  Viewer is refused there (`403`).
- **Who grants it.** A Platform Administrator grants or revokes Platform Viewer from the
  platform user page (`PATCH /platform/users/{id}/platform-viewer` with a 1–1000
  character reason), audited as `platform.user_viewer.granted` / `.revoked`. Setting the
  state it already has is `409`.
- **The web app matches the API.** The Platform route admits a Platform Viewer on Usage
  alone and redirects them there from any other Platform page; their Platform rail and
  panel list Usage's Overview only, and the dashboard sends a viewer without an
  Organization to it.
- **One Usage area.** On the Platform rail, Usage holds Overview, Organizations, Users,
  Costs and Billing; there is no separate Spend area. A Platform Viewer's panel lists the
  first three.
- **Overview.** The period's spend, credit sold and amount paid, each with its change
  against the window of the same length just before (`totals.previous`), and today's
  combined balance; spend per UTC calendar month for the last 12 months, stacked by the
  five Organizations that spent most in those months, the rest as "Other organizations"
  and the unattributed bucket last (`GET /platform/usage/monthly`; the month in progress
  is to date); the ten Organizations that spent most in the period; and Organizations on
  credit with 20% or less of their credit granted (`credit_granted_usd`) left, or none.
  The chart's colours are the dataviz skill's validated categorical slots, which pass for
  stacked segments; four sit below 3:1 on white, so the chart has a legend, a tooltip per
  month and a table view.
- **Organizations and Users pages: search and filters are the reader's, kept in the
  address.** Organizations searches name, id and owner (`org`), filters by billing
  (`billing`: on credit, renewing limit, trial) and by spend in the period (`spent`);
  Users searches name, email and owned Organizations (`user`) and filters by spend
  (`spent`). Filtering is done in the browser over the one read. Each table's footer
  totals the rows its filters show, and CSV export takes those rows.
- **Organization detail** (`GET /platform/usage/organizations/{id}`, the same viewer
  guard): the Organization's row as the Organizations page shows it; its Tier, creation
  date, live Agents and Members; its spend per month for 12 months stacked by its five
  Agents that spent most (calls without an Agent, such as Agent Memory, by the name their
  records captured); per Agent in the period with the change from the window before; per
  model in the period; and its credit history, newest first. The credit history leaves out
  the payment reference and who made each change. An Organization deleted since it spent
  is read from its cost records alone; one with neither a row nor records is `404`. The
  Organizations table, the Overview's lists and the Users page's Organization chips open it.
- **Each Organization and owner carries its spend in the window before**
  (`previous_period_spend`, from the same pass over the cost records), shown as a change
  beside its spend in the period ("new" when nothing was spent before; none for a deleted
  Organization). Organizations' columns are grouped as In period, To date and Credit;
  balance shows what is left of the credit granted, flagged Low (20% or less) or Out with
  a label and icon, and "Renewing limit" for an Organization not on credit. Unattributed
  spend is a row of its own, shown only with every Organization listed, so the total is
  the platform's. On a phone both tables are lists of cards.

## Source map

| Concern | Source |
| --- | --- |
| Read model and route | `../../api/domains/platform_usage/` |
| Bulk healed and legacy memory spend | `../../api/domains/costs/memory_budget.py` (`spend_outside_team_on_credit`), `../../api/domains/costs/repository.py` |
| Viewer guard | `../../api/domains/auth/utils.py` (`require_platform_viewer`), `../../api/domains/platform_admin/service.py` |
| Granting Platform Viewer | `../../api/domains/users/` (`change_platform_viewer`) |
| Migration | `../../api/migrations/versions/a7d3c9e2f150_platform_viewer.py` |
| UI | `../../web/src/features/platform-usage/`, `../../web/src/routes/_app/dashboard/platform/usage/` (`index.tsx`, `users.tsx`, `organizations/index.tsx`, `organizations/$organizationId.tsx`), `../../web/src/routes/_app/dashboard/platform/route.tsx`, `../../web/src/features/users/components/user-detail.tsx` |
| Tests | `../../api/tests/integration/test_platform_usage.py`, `../../web/tests/e2e/platform-usage.spec.ts` |

## Change impact

Adding a figure, a column or a page to what a Platform Viewer reads is a
data-classification decision under the oversight ADR, not a free consequence of the
data being available. Changing how the Billing page computes a balance must change
`_organization_row` in `../../api/domains/platform_usage/service.py` with it; the
integration test compares the two.
