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

type Place = { start: number; line: number; wording: string; hasQuote: boolean; before: string };

export type TemplateCheckSource = "draft" | "published";

export type TemplateCheckAddress = {
  path: string;
  query: string;
  source: TemplateCheckSource;
  queryKey: readonly unknown[];
  relatedKey: readonly unknown[];
};

export const CHECK_NOTICE =
  "The check looks for lines that conflict with the platform rules. It sends the Template's files to the model provider.";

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
  savedFiles: TemplateFileValues,
): TemplateConflict[] {
  const taken = new Set<string>();
  return conflicts.flatMap((conflict) => {
    const file = TEMPLATE_FILES.find((candidate) => candidate.label === conflict.file);
    if (!file) return [];
    const text = unixLines(files[file.key]);
    const quote = unixLines(conflict.quote);
    const wordings = [
      quote,
      ...conflicts
        .filter((other) => other.file === conflict.file && unixLines(other.quote) === quote)
        .map((other) => unixLines(other.suggestion ?? "")),
    ];
    const saved = placesOf(unixLines(savedFiles[file.key]), wordings, quote);
    const current = placesOf(text, wordings, quote);
    const listed = (place: Place, suggestion: string | null) => {
      const lastLine = place.line + quote.split("\n").length - 1;
      return [{ ...conflict, suggestion, firstLine: place.line, lastLine }];
    };

    const index = saved.findIndex((place) => place.hasQuote && place.line === conflict.firstLine);
    if (index >= 0 && saved.length === current.length) {
      const [was, now] = [saved[index], current[index]];
      const isApplied = now.wording !== was.wording && now.wording === unixLines(conflict.suggestion ?? "");
      if (!now.hasQuote || isApplied) return [];
      const isCertain = saved.length === 1 || now.before === was.before;
      return listed(now, isCertain ? conflict.suggestion : null);
    }
    const distance = (place: Place) => Math.abs(place.line - conflict.firstLine);
    const [nearest] = current
      .filter((place) => place.hasQuote && !taken.has(`${conflict.id}:${place.start}`))
      .sort((one, other) => distance(one) - distance(other));
    if (!nearest) return [];
    taken.add(`${conflict.id}:${nearest.start}`);
    return listed(nearest, null);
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

function placesOf(text: string, wordings: string[], quote: string): Place[] {
  const longestFirst = wordings
    .filter(Boolean)
    .sort((one, other) => other.length - one.length)
    .map((wording) => wording.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  let previousEnd = 0;
  return [...text.matchAll(new RegExp(longestFirst.join("|"), "g"))].map(({ index, 0: wording }) => {
    const linesBefore = text.slice(previousEnd, index).split("\n");
    const sameLine = linesBefore.pop() ?? "";
    const lineAbove = linesBefore.filter((line) => line.trim()).at(-1) ?? "";
    previousEnd = index + wording.length;
    return {
      start: index,
      line: lineAt(text, index + Math.max(0, wording.indexOf(quote))),
      wording,
      hasQuote: wording.includes(quote),
      before: `${lineAbove}\n${sameLine}`,
    };
  });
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
