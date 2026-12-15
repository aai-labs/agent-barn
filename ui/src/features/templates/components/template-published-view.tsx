"use client";

import { useRef, useState } from "react";
import { ArrowLeft, Loader2, Pencil, RefreshCw, Trash2 } from "lucide-react";
import { flushSync } from "react-dom";
import { toast } from "sonner";

import { AppErrorState } from "@/components/app-error-state";
import { ConfirmationDialog } from "@/components/confirmation-dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { toastError } from "@/shared/toast";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

import type {
  TemplateConflict,
  TemplateLineageSummary,
  TemplateRead as PublishedPlatformTemplate,
} from "../schemas";
import { type TemplateScopeRef } from "../scope";
import {
  formFromDraft,
  showQuote,
  type TemplateFileKey,
} from "../utils";
import { useUpdateTemplateFromPlatform } from "../hooks/use-update-template-from-platform";
import { DeleteTemplateDialog } from "./delete-template-dialog";
import { PlatformTemplateArtifactTabs } from "./platform-template-artifact-tabs";
import { useTemplateCheckAddress } from "../hooks/use-template-check-address";
import { TemplateCheckPanel } from "./template-check-panel";

export function TemplatePublishedView({
  scope,
  lineage,
  template,
  versions,
  selectedVersionId,
  isLoading,
  error,
  isStartingDraft,
  canManage = true,
  onRetry,
  onVersionChange,
  onStartEditing,
  onClose,
}: {
  scope: TemplateScopeRef;
  lineage: TemplateLineageSummary | null;
  template: PublishedPlatformTemplate | undefined;
  versions: PublishedPlatformTemplate[];
  selectedVersionId: string | null;
  isLoading: boolean;
  error: unknown;
  isStartingDraft: boolean;
  canManage?: boolean;
  onRetry: () => void;
  onVersionChange: (versionId: string) => void;
  onStartEditing: () => void;
  onClose: () => void;
}) {
  const [selectedFile, setSelectedFile] =
    useState<TemplateFileKey>("soulMd");
  const tabsRef = useRef<HTMLDivElement>(null);
  const checkAddress = useTemplateCheckAddress(scope, template?.templateKey ?? "", "published");
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [updateOpen, setUpdateOpen] = useState(false);
  const applyPlatformUpdate = useUpdateTemplateFromPlatform();
  const isOrg = scope.kind === "organization";
  const isFork = Boolean(template?.forkedFromPlatformTemplateId);
  const isBuiltIn = template?.templateSource === "pre-defined";
  const deleteBlockedReason = !template
    ? null
    : isBuiltIn && !isFork
      ? "Built-in templates cannot be deleted"
      : template.inUse
        ? "This template is being used by an agent"
        : null;
  const templateForm = template ? formFromDraft(template) : null;
  const currentVersion =
    versions.find((version) => version.organizationId !== null) ?? versions[0];
  const isCurrentVersion = template?.id === currentVersion?.id;
  const isBuiltInRestore = isOrg && lineage?.isFork && template?.organizationId === null;

  function openConflict(file: TemplateFileKey, conflict: TemplateConflict) {
    flushSync(() => setSelectedFile(file));
    showQuote(tabsRef.current, conflict.quote, conflict.firstLine);
  }

  return (
    <div>
      <button
        className="inline-flex items-center gap-1.5 text-[0.8125rem] mb-6 px-2 py-1 -ml-2 rounded-lg hover:bg-[var(--bg-soft)] transition-colors"
        style={{ color: "var(--ink-3)" }}
        onClick={onClose}
      >
        <ArrowLeft size={14} /> {scope.kind === "platform" ? "Platform templates" : "Templates"}
      </button>

      {isLoading && (
        <div className="af-card px-6 py-8 animate-pulse">
          <div
            className="h-6 w-56 rounded-md mb-3"
            style={{ background: "var(--bg-soft)" }}
          />
          <div
            className="h-3 w-72 rounded-md"
            style={{ background: "var(--bg-soft)" }}
          />
        </div>
      )}

      {!isLoading && Boolean(error) && (
        <AppErrorState
          error={error}
          title="We couldn&apos;t load this template"
          description="The published template content is unavailable right now."
          onRetry={onRetry}
          retryLabel="Retry template"
          className="p-0"
        />
      )}

      {!isLoading && !error && template && templateForm && (
        <>
          <div className="flex flex-wrap items-start justify-between gap-4 mb-7">
            <div className="min-w-0">
              <h1
                className="text-[28px] font-semibold tracking-tight m-0 mb-1 truncate"
                style={{ color: "var(--ink)" }}
              >
                {template.templateName}
              </h1>
              <p className="text-[14px] m-0" style={{ color: "var(--ink-3)" }}>
                Version v{template.version}
                {isOrg && template.organizationId === null && " · Built-in"}
                {isOrg && isFork && (
                  <>
                    {" · Organization fork"}
                    {template.forkBaselinePlatformVersion != null &&
                      ` · Platform baseline v${template.forkBaselinePlatformVersion}`}
                  </>
                )}
              </p>
            </div>
            <div className="flex items-center gap-2">
              <Select
                value={selectedVersionId ?? undefined}
                onValueChange={onVersionChange}
              >
                <SelectTrigger
                  className="w-auto min-w-32"
                  aria-label="Published version"
                >
                  <SelectValue placeholder="Select version" />
                </SelectTrigger>
                <SelectContent>
                  <SelectGroup>
                    {versions.map((version) => (
                      <SelectItem key={version.id} value={version.id}>
                        <span>v{version.version}</span>
                        {isOrg && version.organizationId === null && (
                          <span className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">
                            Built-in
                          </span>
                        )}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                </SelectContent>
              </Select>
              <span
                className="flex-shrink-0 text-[11.5px] font-semibold px-2.5 py-1 rounded-full"
                style={
                  isCurrentVersion
                    ? { color: "var(--ok)", background: "var(--ok-soft)" }
                    : { color: "var(--ink-3)", background: "var(--bg-soft)" }
                }
              >
                {isCurrentVersion ? "Current" : isBuiltInRestore ? "Built-in source" : "Historical"}
              </span>
              {lineage?.hasDraft && (
                <span
                  className="flex-shrink-0 text-[11.5px] font-semibold px-2.5 py-1 rounded-full"
                  style={{
                    color: "var(--warn)",
                    background: "var(--warn-soft)",
                  }}
                >
                  Draft in progress
                </span>
              )}
            </div>
          </div>

          <div className="af-card overflow-hidden">
            <div
              className="border-b px-6 py-5"
              style={{ borderColor: "var(--line)" }}
            >
              <p
                className="text-[13px] leading-[1.5] m-0"
                style={{ color: "var(--ink-3)" }}
              >
                This published version is read-only. Restore it as a new draft
                to roll the lineage back without altering its immutable history.
                {isBuiltInRestore && (
                  <> Publishing this draft creates a new Organization fork version;
                    earlier edits and Agent pins are preserved.</>
                )}
              </p>
            </div>

            <div className="px-6 py-6 flex flex-col gap-6">
              {template.description && (
                <section>
                  <h2
                    className="text-[14px] font-semibold m-0 mb-2"
                    style={{ color: "var(--ink)" }}
                  >
                    Description
                  </h2>
                  <p
                    className="text-[13.5px] leading-[1.6] m-0"
                    style={{ color: "var(--ink-2)" }}
                  >
                    {template.description}
                  </p>
                </section>
              )}

              <section className="flex flex-col gap-3">
                <div>
                  <h2
                    className="text-[14px] font-semibold m-0"
                    style={{ color: "var(--ink)" }}
                  >
                    Prompt artifacts
                  </h2>
                  <p
                    className="text-[12.5px] mt-1"
                    style={{ color: "var(--ink-3)" }}
                  >
                    Markdown files rendered into agents using this platform
                    template.
                  </p>
                </div>
                {canManage && isCurrentVersion && (!isOrg || template.organizationId !== null) && (
                  <TemplateCheckPanel
                    key={template.id}
                    address={checkAddress}
                    onOpenConflict={openConflict}
                  />
                )}
                <div ref={tabsRef}>
                  <PlatformTemplateArtifactTabs
                    value={selectedFile}
                    onValueChange={setSelectedFile}
                    renderContent={({ key, label }) => (
                      <pre
                        className="af-input min-h-[360px] overflow-auto whitespace-pre-wrap font-mono text-[12.5px] leading-[1.65]"
                        aria-label={`${label} content`}
                      >
                        {templateForm.files[key]}
                      </pre>
                    )}
                  />
                </div>
              </section>

              <section>
                <h2
                  className="text-[14px] font-semibold m-0 mb-2"
                  style={{ color: "var(--ink)" }}
                >
                  Required skills
                </h2>
                {template.requiredSkills.length === 0 ? (
                  <p
                    className="text-[13px] m-0"
                    style={{ color: "var(--ink-4)" }}
                  >
                    No required skills.
                  </p>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {template.requiredSkills.map((skill) => (
                      <span
                        key={skill.id}
                        className="rounded-full px-2.5 py-1 text-[12px]"
                        style={{
                          color: "var(--ink-2)",
                          background: "var(--bg-soft)",
                          border: "1px solid var(--line)",
                        }}
                      >
                        {skill.groupKey ? `${skill.groupKey}: ` : ""}
                        {skill.name}
                      </span>
                    ))}
                  </div>
                )}
              </section>
            </div>

            <div
              className="border-t px-6 py-4"
              style={{ borderColor: "var(--line)" }}
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <button className="af-btn" onClick={onClose}>
                    Close
                  </button>
                  {isOrg && canManage && (
                    <TooltipProvider>
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <span>
                            <button
                              className="af-btn af-btn-danger"
                              onClick={() => setDeleteOpen(true)}
                              disabled={deleteBlockedReason !== null}
                            >
                              <Trash2 size={14} /> Delete
                            </button>
                          </span>
                        </TooltipTrigger>
                        {deleteBlockedReason && (
                          <TooltipContent>{deleteBlockedReason}</TooltipContent>
                        )}
                      </Tooltip>
                    </TooltipProvider>
                  )}
                  {isOrg && canManage && isFork && lineage?.platformUpdateAvailable && (
                    <button className="af-btn" onClick={() => setUpdateOpen(true)}>
                      <RefreshCw size={14} /> Apply platform update
                    </button>
                  )}
                </div>
                {canManage && (
                  <button
                    className="af-btn af-btn-primary"
                    onClick={onStartEditing}
                    disabled={isStartingDraft}
                  >
                    {isStartingDraft ? (
                      <Loader2 size={14} className="animate-spin" />
                    ) : (
                      <Pencil size={14} />
                    )}
                    {lineage?.hasDraft
                      ? "Continue editing draft"
                      : isBuiltInRestore
                        ? `Restore Built-in v${template.version} as draft`
                        : isCurrentVersion
                          ? "Start draft"
                          : `Restore v${template.version} as draft`}
                  </button>
                )}
              </div>
            </div>
          </div>
        </>
      )}

      <DeleteTemplateDialog
        template={template ?? null}
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        onDeleted={onClose}
      />

      <ConfirmationDialog
        open={updateOpen}
        onOpenChange={setUpdateOpen}
        title="Apply platform template update?"
        description="This clones the latest Platform Template content and required skills into a new organization version. Existing Agents remain pinned to their current versions."
        confirmLabel="Apply update"
        pendingLabel="Applying…"
        isPending={applyPlatformUpdate.isPending}
        icon={<RefreshCw size={18} />}
        onConfirm={async () => {
          if (!template) return;
          try {
            await applyPlatformUpdate.mutateAsync(template.templateKey);
            toast.success("Platform update applied.");
            setUpdateOpen(false);
            onRetry();
          } catch (error) {
            toastError(error, "Could not apply the platform update.");
          }
        }}
      />
    </div>
  );
}
