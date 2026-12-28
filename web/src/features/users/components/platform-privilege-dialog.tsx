import { useState } from "react";
import { toast } from "sonner";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

import { type PlatformAccess, usePlatformAccess } from "../hooks/use-platform-privilege";

type PlatformPrivilegeUser = {
  id: string;
  email: string;
  isPlatformAdmin: boolean;
  isPlatformViewer?: boolean;
};

interface PlatformPrivilegeDialogProps {
  user: PlatformPrivilegeUser | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Which access the dialog grants or revokes; Platform Privilege unless told otherwise. */
  access?: PlatformAccess;
}

const NAME: Record<PlatformAccess, string> = { admin: "Platform Privilege", viewer: "Platform Viewer" };

function describe(access: PlatformAccess, granting: boolean, email: string) {
  if (access === "viewer") {
    return granting
      ? `${email} will be able to read the platform Usage page: spend, credit and balances per organization and per owner. Nothing else on the platform, and no changes.`
      : `${email} will lose the platform Usage page on their next request.`;
  }
  return granting
    ? `${email} will be able to view platform-level user and organization lists and manage Platform Privilege.`
    : `${email} will lose platform-level authority on their next request.`;
}

export function PlatformPrivilegeDialog({ user, open, onOpenChange, access = "admin" }: PlatformPrivilegeDialogProps) {
  const [reason, setReason] = useState("");
  const privilege = usePlatformAccess();
  const granting = !(access === "admin" ? user?.isPlatformAdmin : user?.isPlatformViewer);
  const name = NAME[access];

  const setOpen = (nextOpen: boolean) => {
    // Pin the dialog open while the mutation is in flight — otherwise Escape,
    // an outside click, or the header close button would dismiss it with no
    // visible sign the request is still running (it isn't cancelled either).
    if (privilege.isPending) return;
    if (!nextOpen) setReason("");
    onOpenChange(nextOpen);
  };

  const submit = () => {
    if (!user || reason.trim().length === 0) return;
    privilege.mutate(
      {
        userId: user.id,
        access,
        grant: granting,
        reason: reason.trim(),
      },
      {
        onSuccess: () => {
          toast.success(granting ? `${name} granted to ${user.email}.` : `${name} revoked from ${user.email}.`);
          setOpen(false);
        },
        onError: (error) => {
          toast.error(error.message || `Unable to change ${name}.`);
        },
      },
    );
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{granting ? `Grant ${name}` : `Revoke ${name}`}</DialogTitle>
          <DialogDescription>{describe(access, granting, user?.email ?? "This user")}</DialogDescription>
        </DialogHeader>

        <div>
          <label
            htmlFor="platform-privilege-reason"
            className="mb-1.5 block text-[13.5px] font-medium"
            style={{ color: "var(--ink)" }}
          >
            Reason
          </label>
          <textarea
            id="platform-privilege-reason"
            className="af-input min-h-24 resize-y"
            maxLength={1000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            placeholder="Why is this change needed?"
            disabled={privilege.isPending}
          />
          <p className="mt-1.5 text-[12.5px]" style={{ color: "var(--ink-3)" }}>
            Required for the security audit record. Do not include passwords, tokens, API keys, or other secrets.
          </p>
        </div>

        <DialogFooter>
          <button type="button" className="af-btn" disabled={privilege.isPending} onClick={() => setOpen(false)}>
            Cancel
          </button>
          <button
            type="button"
            className="af-btn af-btn-primary"
            disabled={reason.trim().length === 0 || privilege.isPending}
            onClick={submit}
          >
            {privilege.isPending
              ? "Saving…"
              : access === "viewer"
                ? granting
                  ? "Grant viewer"
                  : "Revoke viewer"
                : granting
                  ? "Grant privilege"
                  : "Revoke privilege"}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
