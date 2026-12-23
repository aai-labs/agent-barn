import { AlertTriangle, Ban } from "lucide-react";

import { useOrganizationBilling } from "@/features/billing/hooks/use-organization-billing";
import { useTierEntitlements } from "@/features/tiers/hooks/use-tier-entitlements";

import { useActiveOrgRole } from "../hooks/use-active-org-role";
import { useOrganizationLlmBudget } from "../hooks/use-organization-llm-budget";
import { formatRenewal, formatUsage, periodLabel, runsOnCredit } from "../spend-limit";
import { Link } from "@/shared/link";
import { organizationSettingsLink } from "@/features/organizations/links";

function renewalSuffix(renewsAt: string | null | undefined) {
  return renewsAt ? ` It renews on ${formatRenewal(renewsAt)}.` : "";
}

/**
 * The Organization's standing on its own spend limit.
 *
 * `show` picks which state this instance is responsible for, so the page-level
 * warning and the app-wide exhausted notice never both appear at once. Renders
 * nothing when the limit is unset, healthy, or not yet observed — an unknown figure
 * must never be presented as either safe or breached. Nor on the none tier: it runs no
 * agents, and the team page already says to subscribe.
 */
export function LlmBudgetBanner({ show }: { show: "warning" | "exhausted" }) {
  const { budget } = useOrganizationLlmBudget();
  const { selectedOrganization, role } = useActiveOrgRole();
  const onCredit = runsOnCredit(budget?.window);
  const { billing } = useOrganizationBilling(selectedOrganization?.id, { enabled: onCredit && role === "OWNER" });
  const { tier } = useTierEntitlements();

  if (!budget || budget.state !== show) return null;
  if (tier?.activation === "none") return null;
  if (budget.spendUsd == null) return null;

  const exhausted = show === "exhausted";
  const used = formatUsage(budget.spendUsd, budget.limitUsd);
  const message = onCredit
    ? exhausted
      ? `This organization has used all its credit (${used}). Agents can't make model calls until more is added.`
      : `This organization has used ${used} of its credit.`
    : exhausted
      ? `This organization has reached its model spend limit (${used}). Agents can't make model calls until it renews or is raised.${renewalSuffix(budget.renewsAt)}`
      : `This organization has used ${used} of its model spend limit ${periodLabel(budget.window)}.${renewalSuffix(budget.renewsAt)}`;

  return (
    <div
      role="status"
      className="flex items-start gap-2 px-4 py-2.5 text-[13px]"
      style={{
        background: exhausted ? "var(--err-soft)" : "var(--bg-soft)",
        borderBottom: "1px solid var(--line)",
        color: exhausted ? "var(--err)" : "var(--ink-2)",
      }}
    >
      {exhausted ? (
        <Ban width={15} height={15} className="mt-[1px] flex-shrink-0" />
      ) : (
        <AlertTriangle width={15} height={15} className="mt-[1px] flex-shrink-0" />
      )}
      <span>{message}</span>
      {onCredit && billing?.available && selectedOrganization && (
        <Link
          to="/dashboard/$orgId/billing"
          params={{ orgId: selectedOrganization.id }}
          className="ml-auto flex-shrink-0 font-medium underline underline-offset-2"
        >
          Buy credit
        </Link>
      )}
      {!onCredit && exhausted && budget.canManage && selectedOrganization && (
        <Link
          {...organizationSettingsLink(selectedOrganization.id, "spend-limits")}
          className="ml-auto flex-shrink-0 font-medium underline underline-offset-2"
        >
          Raise limit
        </Link>
      )}
    </div>
  );
}
