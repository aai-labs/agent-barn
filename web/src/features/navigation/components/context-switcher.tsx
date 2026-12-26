import { useEffect, useState } from "react";
import { Building2, Check, ChevronsUpDown, Plus, Shield } from "lucide-react";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { CreateOrganizationDialog } from "@/features/organizations/components/create-organization-dialog";
import { useOrganizationSwitch } from "@/features/organizations/hooks/use-organization-switch";

import { organizationInitials } from "../utils";

/**
 * Which Organization (or Platform View) the navigation is showing, and the one place
 * to switch it: the first step of the path bar.
 */
export function ContextSwitcher() {
  const {
    organizations,
    selectedOrganization,
    isPlatformView,
    canEnterPlatform,
    platformLabel,
    canCreateOrganization,
    selectOrganization,
    selectPlatform,
    prefetchSwitchTargets,
    isSwitching,
  } = useOrganizationSwitch();
  const [createOpen, setCreateOpen] = useState(false);
  // Like the rail's links, have every switch target ready in the background, so picking
  // one shows its loading state at once. Reopening prefetches again in case those expired.
  useEffect(() => {
    prefetchSwitchTargets();
  }, [prefetchSwitchTargets]);
  const label = isPlatformView ? platformLabel : (selectedOrganization?.name ?? "Organizations");

  return (
    <>
      {/* Not modal, so opening the create dialog from it leaves the page interactive. */}
      {/* The bar under the trigger covers a pick made before the prefetch finished. */}
      <DropdownMenu modal={false} onOpenChange={(open) => open && prefetchSwitchTargets()}>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label={`Switch organization. Current: ${label}`}
            aria-busy={isSwitching}
            className="af-hover-bg relative flex min-w-0 items-center gap-2 rounded-lg px-2 py-1.5 text-[14px] font-semibold"
            style={{ color: isPlatformView ? "var(--accent-ink)" : "var(--ink)" }}
          >
            <span
              className="grid h-6 w-6 flex-shrink-0 place-items-center rounded-md text-[10.5px] font-bold"
              style={
                isPlatformView
                  ? { background: "var(--accent-color)", color: "#fff" }
                  : { background: "var(--ink)", color: "var(--bg)" }
              }
            >
              {isPlatformView ? <Shield size={13} aria-hidden /> : organizationInitials(label)}
            </span>
            <span className="max-w-[220px] truncate">{label}</span>
            <ChevronsUpDown size={14} aria-hidden style={{ color: "var(--ink-4)" }} />
            <span aria-hidden className="af-link-pending" data-pending={isSwitching} />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent side="bottom" align="start" sideOffset={6} className="w-64">
          {organizations.length > 0 && <DropdownMenuLabel>Organizations</DropdownMenuLabel>}
          {organizations.map((org) => {
            const isSelected = !isPlatformView && org.id === selectedOrganization?.id;
            return (
              <DropdownMenuItem key={org.id} onSelect={() => selectOrganization(org)}>
                <Building2 aria-hidden />
                <span className="flex-1 truncate">{org.name}</span>
                {isSelected && <Check aria-label="Current" />}
              </DropdownMenuItem>
            );
          })}
          {canEnterPlatform && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={selectPlatform}>
                <Shield aria-hidden className="text-[#4338ca]" />
                <span className="flex-1">{platformLabel}</span>
                {isPlatformView && <Check aria-label="Current" />}
              </DropdownMenuItem>
            </>
          )}
          {/* The owner of a running trial creates no other organizations; the API refuses them. */}
          {canCreateOrganization && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuItem onSelect={() => setCreateOpen(true)}>
                <Plus aria-hidden />
                Create organization
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <CreateOrganizationDialog open={createOpen} onOpenChange={setCreateOpen} />
    </>
  );
}
