"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  ArrowLeft,
  CircleDashed,
  Eye,
  Loader2,
  Pencil,
  Save,
  Trash2,
  Upload,
} from "lucide-react";
import { flushSync } from "react-dom";
import { toast } from "sonner";

import { ConfirmationDialog } from "@/components/confirmation-dialog";

import {
  useCreateTemplateDraft,
  useDiscardTemplateDraft,
  usePublishTemplateDraft,
  useStartTemplateDraft,
  useUpdateTemplateDraft,
} from "../hooks/use-template-actions";
import { useTemplateCheckAddress } from "../hooks/use-template-check-address";
import { useTemplateSkills } from "../hooks/use-template-skills";
import { useTemplateDraft } from "../hooks/use-template-draft";
import { useTemplateVersions } from "../hooks/use-template-versions";
import type { TemplateConflict, TemplateLineageSummary } from "../schemas";
import { type TemplateScopeRef, templateSkillScope } from "../scope";
import {
  blankTemplateFiles,
  CHECK_NOTICE,
  formFromDraft,
  requiredSkillPayload,
  showQuote,
  withSuggestion,
  type TemplateFileKey,
  type TemplateForm,
} from "../utils";
import { PlatformTemplateArtifactTabs } from "./platform-template-artifact-tabs";
import { TemplatePublishedView } from "./template-published-view";
import { PlatformTemplateSkillCheckbox } from "./platform-template-skill-checkbox";
import { PlatformTemplateSkillGroup } from "./platform-template-skill-group";
import { TemplateCheckPanel } from "./template-check-panel";
import { TemplatePublishCheck } from "./template-publish-check";

type ConfirmationKind = "publish" | "discard" | "close" | "view-published";

type ConfirmationConfig = {
  title: ReactNode;
  description: ReactNode;
  confirmLabel: string;
  pendingLabel: string;
  onConfirm: () => void | Promise<void>;
  isPending?: boolean;
  variant?: "default" | "destructive";
  icon: ReactNode;
  children?: ReactNode;
};

function emptyForm(): TemplateForm {
  return {
    templateName: "",
    description: "",
    files: blankTemplateFiles(),
    standaloneSkillIds: [],
    skillGroups: [],
    skillVersions: {},
  };
}

export function TemplateEditor({
  scope,
  canManage = true,
  isNew,
  templateKey,
  lineage,
  onClose,
  onCreated,
  onChanged,
}: {
  scope: TemplateScopeRef;
  canManage?: boolean;
  isNew: boolean;
  templateKey: string | null;
  lineage: TemplateLineageSummary | null;
  onClose: () => void;
  onCreated: (templateKey: string) => void;
  onChanged: () => void;
}) {
  const isPlatform = scope.kind === "platform";
  const skillScope = templateSkillScope(scope);
  const hasPublishedVersion =
    !isNew && Boolean(lineage && lineage.latestPublishedVersion !== null);
  const [isEditing, setIsEditing] = useState(canManage && (isNew || !hasPublishedVersion));
  const [started, setStarted] = useState(false);
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null);
  const shouldLoadDraft =
    !isNew &&
    isEditing &&
    Boolean(lineage) &&
    (Boolean(lineage?.hasDraft) || started);
  const {
    versions: publishedVersions,
    isLoading: isPublishedLoading,
    error: publishedError,
    refetch: refetchPublishedVersions,
  } = useTemplateVersions(scope, templateKey, hasPublishedVersion);
  const {
    draft,
    isLoading: isDraftLoading,
    error: draftError,
  } = useTemplateDraft(scope, templateKey, shouldLoadDraft);
  const {
    skills,
    isLoading: isSkillsLoading,
    error: skillsError,
  } = useTemplateSkills(scope, true);
  const startDraft = useStartTemplateDraft(scope);
  const createDraft = useCreateTemplateDraft(scope);
  const updateDraft = useUpdateTemplateDraft(scope);
  const discardDraft = useDiscardTemplateDraft(scope);
  const publishDraft = usePublishTemplateDraft(scope);
  const [form, setForm] = useState<TemplateForm>(emptyForm);
  const [selectedFile, setSelectedFile] =
    useState<TemplateFileKey>("soulMd");
  const [skillSearch, setSkillSearch] = useState("");
  const [dirty, setDirty] = useState(false);
  const [confirmation, setConfirmation] = useState<ConfirmationKind | null>(
    null,
  );
  const initializedDraftId = useRef<string | null>(null);
  const tabsRef = useRef<HTMLDivElement>(null);
  const checkAddress = useTemplateCheckAddress(scope, templateKey ?? "", "draft");

  const currentDraft = draft ?? startDraft.data;
  const canEdit = isNew || Boolean(currentDraft);
  const pending =
    startDraft.isPending ||
    createDraft.isPending ||
    updateDraft.isPending ||
    discardDraft.isPending ||
    publishDraft.isPending;
  const publishedTemplate = useMemo(
    () =>
      publishedVersions.find(
        (version) => version.id === selectedVersionId,
      ) ??
      publishedVersions.find((version) => version.organizationId !== null) ??
      publishedVersions[0],
    [publishedVersions, selectedVersionId],
  );

  useEffect(() => {
    if (!currentDraft || initializedDraftId.current === currentDraft.id) return;
    initializedDraftId.current = currentDraft.id;
    setForm(formFromDraft(currentDraft));
    setDirty(false);
  }, [currentDraft]);

  const skillMap = useMemo(
    () => new Map(skills.map((skill) => [skill.id, skill])),
    [skills],
  );
  const selectedSkillIds = useMemo(
    () =>
      new Set([
        ...form.standaloneSkillIds,
        ...form.skillGroups.flatMap((group) => group.skillIds),
      ]),
    [form.skillGroups, form.standaloneSkillIds],
  );
  const visibleSkills = useMemo(() => {
    const normalized = skillSearch.trim().toLowerCase();
    if (!normalized) return skills;
    return skills.filter((skill) =>
      skill.name.toLowerCase().includes(normalized),
    );
  }, [skillSearch, skills]);

  function patchForm(
    updater: (previous: TemplateForm) => TemplateForm,
  ) {
    setForm((previous) => updater(previous));
    setDirty(true);
  }

  function openConflict(file: TemplateFileKey, conflict: TemplateConflict) {
    flushSync(() => setSelectedFile(file));
    showQuote(tabsRef.current, conflict.quote, conflict.firstLine);
  }

  function applySuggestion(file: TemplateFileKey, conflict: TemplateConflict) {
    const text = withSuggestion(form.files[file], conflict);
    if (text === null || conflict.suggestion === null) return;
    flushSync(() => {
      setSelectedFile(file);
      setFileValue(file, text);
    });
    showQuote(tabsRef.current, conflict.suggestion, conflict.firstLine);
  }

  function setFileValue(file: TemplateFileKey, value: string) {
    patchForm((previous) => ({
      ...previous,
      files: { ...previous.files, [file]: value },
    }));
  }

  function toggleStandaloneSkill(skillId: string, latestVersion: number | null) {
    patchForm((previous) => ({
      ...previous,
      standaloneSkillIds: previous.standaloneSkillIds.includes(skillId)
        ? previous.standaloneSkillIds.filter((id) => id !== skillId)
        : [...previous.standaloneSkillIds, skillId],
      skillVersions: previous.standaloneSkillIds.includes(skillId)
        ? Object.fromEntries(Object.entries(previous.skillVersions).filter(([id]) => id !== skillId))
        : latestVersion === null
          ? previous.skillVersions
          : { ...previous.skillVersions, [skillId]: latestVersion },
    }));
  }

  function toggleGroupSkill(groupKey: string, skillId: string, latestVersion: number | null) {
    const group = form.skillGroups.find((item) => item.groupKey === groupKey);
    const selected = group?.skillIds.includes(skillId) ?? false;
    const canRemove = selected && (group?.skillIds.length ?? 0) > 1;
    patchForm((previous) => ({
      ...previous,
      skillGroups: previous.skillGroups.map((group) => {
        if (group.groupKey !== groupKey) return group;
        if (group.skillIds.includes(skillId)) {
          if (group.skillIds.length === 1) return group;
          return {
            ...group,
            skillIds: group.skillIds.filter((id) => id !== skillId),
          };
        }
        return { ...group, skillIds: [...group.skillIds, skillId] };
      }),
      skillVersions: canRemove
        ? Object.fromEntries(Object.entries(previous.skillVersions).filter(([id]) => id !== skillId))
        : !selected && latestVersion !== null
          ? { ...previous.skillVersions, [skillId]: latestVersion }
          : previous.skillVersions,
    }));
  }

  function updateSkillVersion(skillId: string, version: number) {
    patchForm((previous) => ({
      ...previous,
      skillVersions: { ...previous.skillVersions, [skillId]: version },
    }));
  }

  async function handleStartDraft() {
    if (isNew || !templateKey) return;
    try {
      const result = await startDraft.mutateAsync({ templateKey });
      setStarted(true);
      initializedDraftId.current = result.id;
      setForm(formFromDraft(result));
      setDirty(false);
    } catch {
      // The mutation error is rendered on the page.
    }
  }

  async function handleSave() {
    if (!canEdit) return;
    if (isNew && !form.templateName.trim()) {
      toast.error("Give the template a name before saving.");
      return;
    }

    const payload = {
      description: form.description.trim() || null,
      ...form.files,
      ...requiredSkillPayload(form),
    };

    try {
      if (isNew) {
        const created = await createDraft.mutateAsync({
          templateName: form.templateName.trim(),
          ...payload,
        });
        toast.success(`${created.templateName} draft created.`);
        onChanged();
        onCreated(created.templateKey);
        return;
      }

      const updated = await updateDraft.mutateAsync({
        templateKey: templateKey!,
        ...payload,
      });
      initializedDraftId.current = updated.id;
      setForm(formFromDraft(updated));
      setDirty(false);
      toast.success("Draft saved.");
      onChanged();
    } catch {
      // The mutation error is rendered on the page.
    }
  }

  function handleDiscard() {
    if (!templateKey || !currentDraft) return;
    setConfirmation("discard");
  }

  async function confirmDiscard() {
    if (!templateKey || !currentDraft) return;
    setConfirmation(null);
    try {
      await discardDraft.mutateAsync(templateKey);
      toast.success("Draft discarded.");
      onChanged();
      onClose();
    } catch {
      // The mutation error is rendered on the page.
    }
  }

  function handlePublish() {
    if (!templateKey || !currentDraft || dirty) return;
    setConfirmation("publish");
  }

  async function confirmPublish() {
    if (!templateKey || !currentDraft || dirty) return;
    setConfirmation(null);
    try {
      const published = await publishDraft.mutateAsync(templateKey);
      toast.success(
        `${currentDraft.templateName} v${published.version} published.`,
      );
      onChanged();
      onClose();
    } catch {
      // The mutation error is rendered on the page.
    }
  }

  function requestClose() {
    if (dirty) {
      setConfirmation("close");
      return;
    }
    onClose();
  }

  function confirmClose() {
    setConfirmation(null);
    onClose();
  }

  function viewPublishedVersion() {
    if (dirty) {
      setConfirmation("view-published");
      return;
    }
    confirmViewPublishedVersion();
  }

  function confirmViewPublishedVersion() {
    if (currentDraft) {
      setForm(formFromDraft(currentDraft));
      setDirty(false);
    }
    setConfirmation(null);
    setIsEditing(false);
  }

  const mutationError =
    startDraft.error ??
    createDraft.error ??
    updateDraft.error ??
    discardDraft.error ??
    publishDraft.error;
  const editorError = mutationError ?? draftError ?? skillsError;
  const errorMessage =
    editorError instanceof Error ? editorError.message : null;
  const templateName = isNew
    ? form.templateName || (isPlatform ? "New platform template" : "New template")
    : (currentDraft?.templateName ??
      lineage?.templateName ??
      (isPlatform ? "Platform template" : "Template"));
  const templateMeta = isNew
    ? "Create an unpublished template draft. It becomes visible to organizations only after publishing."
    : lineage?.latestPublishedVersion
      ? `Published v${lineage.latestPublishedVersion}`
      : "Not published";

  const confirmationConfig: ConfirmationConfig | null =
    confirmation === "publish"
      ? {
          title: isPlatform ? "Publish platform template?" : "Publish template?",
          description: (
            <>
              Publish {currentDraft?.templateName ?? "this template"} as a new
              version? Organizations will be able to use the new platform
              version.
            </>
          ),
          confirmLabel: "Publish template",
          pendingLabel: "Publishing…",
          onConfirm: confirmPublish,
          isPending: publishDraft.isPending,
          icon: <Upload size={18} />,
          children: (
            <>
              {templateKey && <TemplatePublishCheck address={checkAddress} />}
              <div
                className="mt-5 rounded-xl px-4 py-3"
                style={{
                  background: "var(--bg-soft)",
                  border: "1px solid var(--line)",
                }}
              >
                <div
                  className="text-[12.5px] font-semibold"
                  style={{ color: "var(--ink-2)" }}
                >
                  What happens next
                </div>
                <div
                  className="mt-1 text-[12.5px] leading-[1.5]"
                  style={{ color: "var(--ink-3)" }}
                >
                  A new immutable version will be created and this draft will be
                  cleared. Existing agents stay on their current versions.
                </div>
              </div>
            </>
          ),
        }
      : confirmation === "discard"
        ? {
            title: "Discard draft?",
            description: (
              <>
                Discard the unpublished draft for {currentDraft?.templateName ?? "this template"}?
                The last published version will remain unchanged.
              </>
            ),
            confirmLabel: "Discard draft",
            pendingLabel: "Discarding…",
            onConfirm: confirmDiscard,
            isPending: discardDraft.isPending,
            variant: "destructive",
            icon: <Trash2 size={18} />,
            children: (
              <div
                className="mt-5 rounded-xl px-4 py-3"
                style={{
                  background: "var(--err-soft)",
                  border: "1px solid color-mix(in srgb, var(--err) 25%, transparent)",
                }}
              >
                <div
                  className="text-[12.5px] font-semibold"
                  style={{ color: "var(--err)" }}
                >
                  Published versions are safe
                </div>
                <div
                  className="mt-1 text-[12.5px] leading-[1.5]"
                  style={{ color: "var(--ink-3)" }}
                >
                  Only the unpublished draft will be removed.
                </div>
              </div>
            ),
          }
        : confirmation === "close"
          ? {
              title: "Close without saving?",
              description:
                "You have unsaved changes. Close this editor without saving them?",
              confirmLabel: "Close without saving",
              pendingLabel: "Closing…",
              onConfirm: confirmClose,
              icon: <ArrowLeft size={18} />,
            }
          : confirmation === "view-published"
            ? {
                title: "Leave draft editing?",
                description:
                  "You have unsaved changes. Leave draft editing? Your unsaved changes will be discarded.",
                confirmLabel: "Leave editing",
                pendingLabel: "Leaving…",
                onConfirm: confirmViewPublishedVersion,
                icon: <Eye size={18} />,
              }
            : null;

  async function handleStartEditing() {
    if (!templateKey) return;
    if (lineage?.hasDraft) {
      setIsEditing(true);
      return;
    }

    try {
      const result = await startDraft.mutateAsync({
        templateKey,
        sourceVersion: publishedTemplate?.version,
        sourceScope: publishedTemplate?.organizationId ? "organization" : "platform",
      });
      setStarted(true);
      setIsEditing(true);
      initializedDraftId.current = result.id;
      setForm(formFromDraft(result));
      setDirty(false);
    } catch {
      // The mutation error is rendered on the page.
    }
  }

  if (!isEditing) {
    return (
      <TemplatePublishedView
        scope={scope}
        canManage={canManage}
        lineage={lineage}
        template={publishedTemplate}
        isLoading={isPublishedLoading}
        error={
          publishedError ??
          (mutationError instanceof Error ? mutationError : null)
        }
        isStartingDraft={startDraft.isPending}
        versions={publishedVersions}
        selectedVersionId={publishedTemplate?.id ?? null}
        onRetry={() => void refetchPublishedVersions()}
        onVersionChange={setSelectedVersionId}
        onStartEditing={() => void handleStartEditing()}
        onClose={requestClose}
      />
    );
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2 mb-6">
        <button
          className="inline-flex items-center gap-1.5 text-[0.8125rem] px-2 py-1 -ml-2 rounded-lg hover:bg-[var(--bg-soft)] transition-colors disabled:opacity-60"
          style={{ color: "var(--ink-3)" }}
          onClick={requestClose}
          disabled={pending}
        >
          <ArrowLeft size={14} /> {isPlatform ? "Platform templates" : "Templates"}
        </button>
        {!isNew && hasPublishedVersion && (
          <button
            className="af-btn af-btn-sm"
            onClick={viewPublishedVersion}
            disabled={pending}
          >
            <Eye size={14} /> View published version
          </button>
        )}
      </div>

      <div className="flex flex-wrap items-start justify-between gap-4 mb-7">
        <div className="min-w-0">
          <h1
            className="text-[28px] font-semibold tracking-tight m-0 mb-1 truncate"
            style={{ color: "var(--ink)" }}
          >
            {templateName}
          </h1>
          <p className="text-[14px] m-0" style={{ color: "var(--ink-3)" }}>
            {templateMeta}
          </p>
        </div>
        {!isNew && lineage?.hasDraft && currentDraft && (
          <span
            className="flex-shrink-0 text-[11.5px] font-semibold px-2.5 py-1 rounded-full"
            style={{ color: "var(--warn)", background: "var(--warn-soft)" }}
          >
            Draft in progress
          </span>
        )}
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
            {isNew
              ? `Define the prompt artifacts and required skills for this template. Save it as a draft before publishing. Saving the draft checks it. ${CHECK_NOTICE}`
              : "Edit the draft Markdown artifacts and required skills. Published versions remain immutable."}
          </p>
        </div>

        <div className="px-6 py-6">
          {errorMessage && (
            <div
              className="rounded-xl px-4 py-3 mb-5"
              style={{
                background: "var(--err-soft)",
                border:
                  "1px solid color-mix(in srgb, var(--err) 30%, transparent)",
              }}
            >
              <div
                className="font-medium text-[13px]"
                style={{ color: "var(--err)" }}
              >
                Could not complete the request
              </div>
              <div
                className="text-[12.5px] mt-0.5"
                style={{ color: "var(--err)" }}
              >
                {errorMessage}
              </div>
            </div>
          )}

          {!isNew && !currentDraft && isDraftLoading && (
            <div
              className="flex items-center gap-2 text-[13px]"
              style={{ color: "var(--ink-3)" }}
            >
              <Loader2 size={14} className="animate-spin" /> Loading draft…
            </div>
          )}

          {!isNew && !currentDraft && !isDraftLoading && !lineage?.hasDraft && (
            <div className="af-card px-5 py-5">
              <div className="flex items-center gap-2 mb-2">
                <CircleDashed size={16} style={{ color: "var(--ink-4)" }} />
                <div
                  className="font-semibold text-[15px]"
                  style={{ color: "var(--ink)" }}
                >
                  No draft in progress
                </div>
              </div>
              <p
                className="text-[13.5px] leading-[1.5] mb-5"
                style={{ color: "var(--ink-3)" }}
              >
                Start a draft from the latest published version, edit the
                Markdown artifacts, then save or publish it when ready.
              </p>
              <button
                className="af-btn af-btn-primary"
                onClick={() => void handleStartDraft()}
                disabled={pending}
              >
                {pending ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <Pencil size={14} />
                )}{" "}
                Start draft
              </button>
            </div>
          )}

          {canEdit && (
            <div className="flex flex-col gap-6">
              <section className="flex flex-col gap-4">
                <div>
                  <h3
                    className="text-[14px] font-semibold m-0"
                    style={{ color: "var(--ink)" }}
                  >
                    Template details
                  </h3>
                  <p
                    className="text-[12.5px] mt-1"
                    style={{ color: "var(--ink-3)" }}
                  >
                    The name is a display label; the system assigns the lineage key
                    automatically when it is saved.
                  </p>
                </div>
                <label
                  className="flex flex-col gap-1.5 text-[13px] font-medium"
                  style={{ color: "var(--ink-2)" }}
                >
                  Template name
                  <input
                    className="af-input"
                    aria-label="Template name"
                    value={form.templateName}
                    disabled={!isNew}
                    onChange={(event) =>
                      patchForm((previous) => ({
                        ...previous,
                        templateName: event.target.value,
                      }))
                    }
                    placeholder="Code reviewer"
                  />
                </label>
                <label
                  className="flex flex-col gap-1.5 text-[13px] font-medium"
                  style={{ color: "var(--ink-2)" }}
                >
                  Description
                  <textarea
                    className="af-input resize-y min-h-20"
                    aria-label="Description"
                    value={form.description}
                    maxLength={500}
                    onChange={(event) =>
                      patchForm((previous) => ({
                        ...previous,
                        description: event.target.value,
                      }))
                    }
                    placeholder="A short summary of what this template does…"
                  />
                </label>
              </section>

              <section className="flex flex-col gap-3">
                <div>
                  <h3
                    className="text-[14px] font-semibold m-0"
                    style={{ color: "var(--ink)" }}
                  >
                    Prompt artifacts
                  </h3>
                  <p
                    className="text-[12.5px] mt-1"
                    style={{ color: "var(--ink-3)" }}
                  >
                    Edit the raw Markdown files that are rendered into agents
                    using this template.
                  </p>
                </div>
                {!isNew && templateKey && (
                  <TemplateCheckPanel
                    key={currentDraft?.updatedAt}
                    address={checkAddress}
                    unsavedFiles={dirty ? form.files : undefined}
                    savedFiles={currentDraft}
                    onOpenConflict={openConflict}
                    onUseSuggestion={applySuggestion}
                  />
                )}
                <div ref={tabsRef}>
                  <PlatformTemplateArtifactTabs
                    value={selectedFile}
                    onValueChange={setSelectedFile}
                    renderContent={({ key, label }) => (
                      <textarea
                        className="af-input font-mono text-[12.5px] leading-[1.65] resize-y min-h-[360px]"
                        aria-label={`${label} content`}
                        value={form.files[key]}
                        onChange={(event) => setFileValue(key, event.target.value)}
                        spellCheck={false}
                      />
                    )}
                  />
                </div>
              </section>

              <section className="flex flex-col gap-3">
                <div>
                  <h3
                    className="text-[14px] font-semibold m-0"
                    style={{ color: "var(--ink)" }}
                  >
                    Required skills
                  </h3>
                  <p
                    className="text-[12.5px] mt-1"
                    style={{ color: "var(--ink-3)" }}
                  >
                    {isPlatform ? "Only global platform skills" : "Platform and organization skills"} can be required here. Standalone
                    skills are always required; grouped skills mean “at least
                    one of”.
                  </p>
                </div>
                <input
                  className="af-input"
                  aria-label={isPlatform ? "Search platform skills" : "Search skills"}
                  placeholder="Search global skills…"
                  value={skillSearch}
                  onChange={(event) => setSkillSearch(event.target.value)}
                />
                {isSkillsLoading && (
                  <div
                    className="text-[12.5px]"
                    style={{ color: "var(--ink-3)" }}
                  >
                    Loading global skills…
                  </div>
                )}
                {skillsError && (
                  <div
                    className="text-[12.5px]"
                    style={{ color: "var(--err)" }}
                  >
                    {isPlatform ? "Global skills" : "Skills"} could not be loaded.
                  </div>
                )}
                {!isSkillsLoading && !skillsError && (
                  <div className="flex flex-col gap-2">
                    {visibleSkills
                      .filter(
                        (skill) =>
                          !form.skillGroups.some((group) =>
                            group.skillIds.includes(skill.id),
                          ),
                      )
                      .map((skill) => (
                        <PlatformTemplateSkillCheckbox
                          key={skill.id}
                          skill={skill}
                          checked={form.standaloneSkillIds.includes(skill.id)}
                          version={form.skillVersions[skill.id] ?? skill.version}
                          onVersionChange={(version) => updateSkillVersion(skill.id, version)}
                          showVersionPicker
                          onChange={() => toggleStandaloneSkill(skill.id, skill.version)}
                          scope={skillScope}
                        />
                      ))}
                    {form.skillGroups.map((group) => (
                      <PlatformTemplateSkillGroup
                        key={group.groupKey}
                        group={group}
                        skills={visibleSkills}
                        skillMap={skillMap}
                        selectedSkillIds={selectedSkillIds}
                        onToggle={(skillId) =>
                          toggleGroupSkill(group.groupKey, skillId, skillMap.get(skillId)?.version ?? null)
                        }
                        skillVersions={form.skillVersions}
                        onVersionChange={updateSkillVersion}
                        showVersionPicker
                        scope={skillScope}
                      />
                    ))}
                    {visibleSkills.length === 0 &&
                      form.skillGroups.length === 0 && (
                        <div
                          className="text-[12.5px]"
                          style={{ color: "var(--ink-4)" }}
                        >
                          No global skills match.
                        </div>
                      )}
                  </div>
                )}
              </section>
            </div>
          )}
        </div>

        <div
          className="border-t px-6 py-4"
          style={{ borderColor: "var(--line)" }}
        >
          <div className="flex flex-wrap items-center justify-between gap-2 w-full">
            <div className="flex items-center gap-2">
              {!isNew && currentDraft && (
                <button
                  className="af-btn af-btn-danger"
                  onClick={handleDiscard}
                  disabled={pending}
                >
                  <Trash2 size={14} /> Discard
                </button>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                className="af-btn"
                onClick={requestClose}
                disabled={pending}
              >
                Close
              </button>
              {canEdit && (
                <>
                  <button
                    className="af-btn"
                    onClick={() => void handleSave()}
                    disabled={pending || (isNew && !form.templateName.trim())}
                  >
                    {createDraft.isPending || updateDraft.isPending ? (
                      <Loader2 size={14} className="animate-spin" />
                    ) : (
                      <Save size={14} />
                    )}{" "}
                    Save draft
                  </button>
                  {!isNew && currentDraft && (
                    <button
                      className="af-btn af-btn-primary"
                      onClick={handlePublish}
                      disabled={pending || dirty}
                      title={
                        dirty ? "Save the draft before publishing" : undefined
                      }
                    >
                      {publishDraft.isPending ? (
                        <Loader2 size={14} className="animate-spin" />
                      ) : (
                        <Upload size={14} />
                      )}{" "}
                      Publish
                    </button>
                  )}
                </>
              )}
            </div>
          </div>
        </div>
      </div>

      {confirmationConfig && (
        <ConfirmationDialog
          open={confirmation !== null}
          onOpenChange={(open) => {
            if (!open) setConfirmation(null);
          }}
          {...confirmationConfig}
        />
      )}
    </div>
  );
}
