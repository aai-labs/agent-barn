import { createQueryKeyStructure } from "@/shared/query-keys";

import type { TemplateConflict } from "./schemas";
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

export type TemplateCheckAddress = {
  path: string;
  query: string;
  source: TemplateCheckSource;
  queryKey: readonly unknown[];
  relatedKey: readonly unknown[];
};

const TEXT_LAYOUT = [
  "fontFamily",
  "fontFeatureSettings",
  "fontSize",
  "fontStretch",
  "fontStyle",
  "fontVariationSettings",
  "fontWeight",
  "letterSpacing",
  "lineHeight",
  "padding",
  "tabSize",
  "wordSpacing",
] as const;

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
    showInTextarea(box, unixLines(quote), firstLine);
  } else if (box) {
    showInText(box, quote, firstLine);
  }
}

export function conflictCount(count: number): string {
  return count === 1
    ? "1 line conflicts with a platform rule"
    : `${count} lines conflict with platform rules`;
}

export function conflictPlace({ file, firstLine, lastLine }: TemplateConflict): string {
  return `${file}, line ${lastLine > firstLine ? `${firstLine}–${lastLine}` : firstLine}`;
}

export function remainingConflicts(
  conflicts: TemplateConflict[],
  files: TemplateFileValues,
): TemplateConflict[] {
  const taken = new Set<string>();
  return conflicts.flatMap((conflict) => {
    const file = TEMPLATE_FILES.find((candidate) => candidate.label === conflict.file);
    if (!file) return [];
    const text = unixLines(files[file.key]);
    const quote = unixLines(conflict.quote);
    const distance = (start: number) => Math.abs(lineAt(text, start) - conflict.firstLine);
    const [nearest] = placesOf(text, quote)
      .filter((start) => !taken.has(`${conflict.id}:${start}`))
      .filter((start) => !isSuggestionApplied(text, start, quote, conflict.suggestion))
      .sort((one, other) => distance(one) - distance(other));
    if (nearest === undefined) return [];
    taken.add(`${conflict.id}:${nearest}`);
    const firstLine = lineAt(text, nearest);
    return [{ ...conflict, firstLine, lastLine: firstLine + quote.split("\n").length - 1 }];
  });
}

export function withSuggestion(text: string, conflict: TemplateConflict): string | null {
  if (conflict.suggestion === null) return null;
  const current = unixLines(text);
  const quote = unixLines(conflict.quote);
  const start = quoteStart(current, quote, conflict.firstLine);
  if (start < 0) return null;
  return current.slice(0, start) + unixLines(conflict.suggestion) + current.slice(start + quote.length);
}

function unixLines(text: string): string {
  return text.replace(/\r\n?/g, "\n");
}

function lineAt(text: string, position: number): number {
  return text.slice(0, position).split("\n").length;
}

function placesOf(text: string, quote: string): number[] {
  const places: number[] = [];
  let start = text.indexOf(quote);
  while (start >= 0) {
    places.push(start);
    start = text.indexOf(quote, start + quote.length);
  }
  return places;
}

function isSuggestionApplied(text: string, start: number, quote: string, suggestion: string | null) {
  const applied = unixLines(suggestion ?? "");
  const offset = applied.indexOf(quote);
  return offset >= 0 && start >= offset && text.startsWith(applied, start - offset);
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
  const style = getComputedStyle(box);
  const copy = document.createElement("div");
  for (const property of TEXT_LAYOUT) copy.style[property] = style[property];
  Object.assign(copy.style, {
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
  const { offsetTop, offsetHeight } = mark;
  copy.remove();

  box.focus({ preventScroll: true });
  box.setSelectionRange(start, start + quote.length);
  box.scrollTop = offsetTop - Math.max(0, (box.clientHeight - offsetHeight) / 2);
  const boxTop = box.getBoundingClientRect().top + box.clientTop;
  centerOnScreen(box, boxTop + offsetTop - box.scrollTop, offsetHeight);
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

  const { top, height } = range.getBoundingClientRect();
  centerOnScreen(box, top, height);
}

function centerOnScreen(box: HTMLElement, top: number, height: number) {
  const marker = document.createElement("div");
  box.after(marker);
  Object.assign(marker.style, {
    position: "relative",
    top: `${top - marker.getBoundingClientRect().top}px`,
    height: `${height}px`,
  });
  marker.scrollIntoView({ block: "center" });
  marker.remove();
}
