import { createQueryKeyStructure } from "@/shared/query-keys";

import { templateScopeCacheKey, type TemplateScopeRef } from "./scope";

export const templatesKey = createQueryKeyStructure("templates");

export const templateDetailKey = (templateKey: string, scope: TemplateScopeRef) =>
  [...templatesKey.detail(templateKey), templateScopeCacheKey(scope)] as const;
export const templateDraftKey = (templateKey: string, scope: TemplateScopeRef) =>
  [...templateDetailKey(templateKey, scope), "draft"] as const;
export const templateVersionsKey = (templateKey: string, scope: TemplateScopeRef) =>
  [...templateDetailKey(templateKey, scope), "versions"] as const;
export const templateChecksKey = (templateKey: string, scope: TemplateScopeRef) =>
  [...templateDetailKey(templateKey, scope), "check"] as const;
export const templateCheckKey = (
  templateKey: string,
  scope: TemplateScopeRef,
  source: TemplateCheckSource,
) => [...templateChecksKey(templateKey, scope), source] as const;
export const templateLineagesKey = (scope: TemplateScopeRef) =>
  templatesKey.list({ scope: { scope: templateScopeCacheKey(scope) } });
export const templateSkillsKey = (scope: TemplateScopeRef) =>
  [...templatesKey.all, "skills", templateScopeCacheKey(scope)] as const;

export type TemplateCheckSource = "draft" | "published";

export const TEMPLATE_FILES = [
  { key: "soulMd", label: "SOUL.md" },
  { key: "identityMd", label: "IDENTITY.md" },
  { key: "userMd", label: "USER.md" },
  { key: "toolsMd", label: "TOOLS.md" },
  { key: "agentsMd", label: "AGENTS.md" },
  { key: "bootMd", label: "BOOT.md" },
  { key: "bootstrapMd", label: "BOOTSTRAP.md" },
  { key: "heartbeatMd", label: "HEARTBEAT.md" },
] as const;

export type TemplateFileKey = (typeof TEMPLATE_FILES)[number]["key"];

export type TemplateFileValues = Record<TemplateFileKey, string>;

export type SkillGroupDraft = {
  groupKey: string;
  skillIds: string[];
};

export type TemplateForm = {
  templateName: string;
  description: string;
  files: TemplateFileValues;
  standaloneSkillIds: string[];
  skillGroups: SkillGroupDraft[];
  skillVersions: Record<string, number>;
};

export function blankTemplateFiles(): TemplateFileValues {
  return Object.fromEntries(
    TEMPLATE_FILES.map(({ key }) => [key, ""]),
  ) as TemplateFileValues;
}

export function formFromDraft(draft: {
  templateName: string;
  description: string | null;
  soulMd: string;
  identityMd: string;
  userMd: string;
  toolsMd: string;
  agentsMd: string;
  bootMd: string;
  bootstrapMd: string;
  heartbeatMd: string;
  requiredSkills: Array<{ id: string; version: number | null; groupKey?: string | null }>;
}): TemplateForm {
  const grouped = new Map<string, string[]>();
  const standaloneSkillIds: string[] = [];
  const skillVersions: Record<string, number> = {};

  for (const skill of draft.requiredSkills) {
    if (skill.version !== null) skillVersions[skill.id] = skill.version;
    if (skill.groupKey) {
      grouped.set(skill.groupKey, [...(grouped.get(skill.groupKey) ?? []), skill.id]);
    } else {
      standaloneSkillIds.push(skill.id);
    }
  }

  return {
    templateName: draft.templateName,
    description: draft.description ?? "",
    files: {
      soulMd: draft.soulMd,
      identityMd: draft.identityMd,
      userMd: draft.userMd,
      toolsMd: draft.toolsMd,
      agentsMd: draft.agentsMd,
      bootMd: draft.bootMd,
      bootstrapMd: draft.bootstrapMd,
      heartbeatMd: draft.heartbeatMd,
    },
    standaloneSkillIds,
    skillGroups: Array.from(grouped, ([groupKey, skillIds]) => ({ groupKey, skillIds })),
    skillVersions,
  };
}

export function requiredSkillPayload(form: TemplateForm) {
  const selectedSkillIds = new Set([
    ...form.standaloneSkillIds,
    ...form.skillGroups.flatMap((group) => group.skillIds),
  ]);
  return {
    requiredSkillIds: form.standaloneSkillIds,
    requiredSkillGroups: form.skillGroups.filter((group) => group.skillIds.length > 0),
    requiredSkillVersions: Object.fromEntries(
      Object.entries(form.skillVersions).filter(([skillId]) => selectedSkillIds.has(skillId)),
    ),
  };
}

export function showQuote(tabs: HTMLElement | null, quote: string, firstLine: number) {
  const box = tabs?.querySelector<HTMLElement>('[role="tabpanel"][data-state="active"] > *');
  if (box instanceof HTMLTextAreaElement) {
    showInTextarea(box, quote.replace(/\r\n?/g, "\n"), firstLine);
  } else if (box) {
    showInText(box, quote, firstLine);
  }
}

function quoteStart(text: string, quote: string, firstLine: number): number {
  let lineStart = 0;
  for (let line = 1; line < firstLine; line++) {
    lineStart = text.indexOf("\n", lineStart) + 1;
    if (lineStart === 0) return -1;
  }
  return text.indexOf(quote, lineStart);
}

function showInTextarea(box: HTMLTextAreaElement, quote: string, firstLine: number) {
  const start = quoteStart(box.value, quote, firstLine);
  if (start < 0) return;
  const { font, letterSpacing, lineHeight, padding, tabSize } = getComputedStyle(box);
  const copy = document.createElement("div");
  Object.assign(copy.style, {
    font,
    letterSpacing,
    lineHeight,
    padding,
    tabSize,
    position: "absolute",
    top: "0",
    visibility: "hidden",
    boxSizing: "border-box",
    width: `${box.clientWidth}px`,
    whiteSpace: "pre-wrap",
    overflowWrap: "break-word",
  });
  const mark = document.createElement("span");
  mark.textContent = quote;
  copy.append(box.value.slice(0, start), mark, box.value.slice(start + quote.length));
  document.body.append(copy);
  const spaceAbove = Math.max(0, (box.clientHeight - mark.offsetHeight) / 2);
  const scrollTop = mark.offsetTop - spaceAbove;
  copy.remove();

  box.focus({ preventScroll: true });
  box.setSelectionRange(start, start + quote.length);
  box.scrollTop = scrollTop;
  box.scrollIntoView({ block: "center" });
}

function showInText(box: HTMLElement, quote: string, firstLine: number) {
  const text = box.firstChild;
  const start = quoteStart(box.textContent ?? "", quote, firstLine);
  if (!text || start < 0) return;
  const range = document.createRange();
  range.setStart(text, start);
  range.setEnd(text, start + quote.length);
  const selection = window.getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);

  const marker = document.createElement("div");
  box.after(marker);
  const { top, height } = range.getBoundingClientRect();
  Object.assign(marker.style, {
    position: "relative",
    top: `${top - marker.getBoundingClientRect().top}px`,
    height: `${height}px`,
  });
  marker.scrollIntoView({ block: "center" });
  marker.remove();
}
