import { createQueryKeyStructure } from "@/shared/query-keys";

export const skillsKey = createQueryKeyStructure("skills");

// Keyed by the endpoint as well as the skill: `basePath` (from `useSkillsBasePath`) names
// the scope and its Organization. The same skill row reads differently depending on which
// scope's endpoint fetched it (isAssignedToAgent, isPinnedByAgent and hasDraft are relative
// to the caller's scope), so a cache hit from one scope must never serve another.
export const skillDetailKey = (skillId: string, basePath: string) => [...skillsKey.detail(skillId), basePath] as const;
export const skillDraftKey = (skillId: string, basePath: string) =>
  [...skillDetailKey(skillId, basePath), "draft"] as const;
export const skillVersionsKey = (skillId: string, basePath: string) =>
  [...skillDetailKey(skillId, basePath), "versions"] as const;
export const skillVersionKey = (skillId: string, version: number, basePath: string) =>
  [...skillDetailKey(skillId, basePath), "versions", version] as const;
export const SKILLS_PAGE_SIZE = 15;

export const SKILL_PROVIDER_LABELS: Record<string, string> = {
  github: "GitHub",
  jira: "Jira",
  confluence: "Confluence",
  bitbucket: "Bitbucket",
  gitlab: "GitLab",
  google_workspace: "Google Workspace",
  gmail: "Gmail",
  gmail_app_password: "Gmail (app password)",
  sharepoint: "SharePoint",
  pipedrive: "Pipedrive",
  apollo: "Apollo",
  merkys: "Merkys",
};

export const ALL_PROVIDERS = Object.entries(SKILL_PROVIDER_LABELS).map(([value, label]) => ({ value, label }));

/** Entry-point file every custom skill must contain. */
export const DEFAULT_ENTRY_PATH = "SKILL.md";

/** Starting content for a new skill, so authors begin from a shape that works. */
export const NEW_SKILL_TEMPLATE = `# Skill name

Describe what this skill does and when the agent should use it.

## When to use

- ...

## How to use

- ...
`;
