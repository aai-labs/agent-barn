// Provider field spec driving the hire-wizard "Integrations" step.
//
// `provider` ids are the backend SecretProvider enum VALUES (sent as-is — humps
// does not transform values). Field `key`s are camelCase and are decamelized to
// the backend content schema's snake_case fields by the axios request interceptor
// (e.g. `siteUrl` -> `site_url`, `apiToken` -> `api_token`). Constant infra fields
// (smtp/imap host+port, folders, …) are NOT inputs here — the backend fills them
// as schema defaults.

export type IntegrationFieldType = "text" | "secret" | "repo-list" | "radio" | "checkbox-list";

export interface IntegrationField {
  key: string;
  label: string;
  type: IntegrationFieldType;
  options?: { label: string; value: string }[];
  dependsOn?: { key: string; value: string };
  required: boolean;
  placeholder?: string;
  hint?: string;
  // A value the user cannot change. The field renders read-only, the value is put into
  // the draft for the request, and "required" counts it as filled. Only for "text" fields.
  fixedValue?: string;
}

export interface IntegrationProvider {
  id: string;
  label: string;
  scopeNote?: string;
  fields: IntegrationField[];
  // When set, the provider is configured via an OAuth flow (an "Authenticate with
  // <provider>" button) instead of manual field entry. "google_oauth" captures a
  // refresh token via the popup flow and writes it to content.refreshToken; the
  // provider id selects which scopes Google is asked for. "microsoft_sign_in" signs in
  // on the agent's Microsoft Teams app; the credential is stored when the sign-in
  // completes, so it never travels with the rest of the form.
  authMethod?: "google_oauth" | "microsoft_sign_in";
  // Fallback shown next to the ✓ when an OAuth provider connects without an identity.
  oauthConnectedNote?: string;
  // The credential can never be given to the agent, so credential isolation is always on.
  // Mirrors the server, which refuses to turn it off. Its two descriptions replace the
  // generic ones before the credential is first saved.
  alwaysIsolated?: { isolatedDescription: string; directDescription: string };
  // false keeps the provider out of every "add" list (integrations, and skills that need
  // it) while credentials an Agent already has still show and can be removed.
  offered?: boolean;
}

export interface IntegrationDraft {
  provider: string;
  content: Record<string, string | string[]>;
  sharedCredentialId?: string;
  existing?: boolean;
  platformDefault?: boolean;
  isolated?: boolean;
}

const AUTO_CONFIGURED_PROVIDER_IDS = new Set<string>();

export function isAutoConfiguredProvider(providerId: string): boolean {
  return AUTO_CONFIGURED_PROVIDER_IDS.has(providerId);
}

export const INTEGRATION_PROVIDERS: IntegrationProvider[] = [
  {
    id: "github",
    label: "GitHub",
    scopeNote:
      "Classic PAT: repo, read:user, read:org — Fine-grained PAT: Contents (read), Pull requests (read + write), Metadata (read, mandatory)",
    fields: [
      {
        key: "token",
        label: "Personal access token",
        type: "secret",
        required: true,
        placeholder: "github_pat_… or ghp_…",
      },
      { key: "owner", label: "Owner / Org", type: "text", required: true, placeholder: "owner-or-org" },
      {
        key: "repos",
        label: "Repositories",
        type: "repo-list",
        required: false,
        placeholder: "repository name",
        hint: "Leave empty to allow access to any repository the token can reach — the agent will need to pass a repo name explicitly.",
      },
    ],
  },
  {
    id: "jira",
    label: "Jira",
    scopeNote:
      "API token inherits your Atlassian account's project permissions — account needs Browse Projects and Add Comments on the target project",
    fields: [
      {
        key: "siteUrl",
        label: "Site URL",
        type: "text",
        required: true,
        placeholder: "https://your-domain.atlassian.net",
      },
      {
        key: "useScopedToken",
        label: "Authentication Type",
        type: "radio",
        required: true,
        hint: 'Choose Scoped token for a token made with "Create API token with scopes", such as a service account\'s. Otherwise choose Non-scoped token.',
        options: [
          { label: "Non-scoped token", value: "false" },
          { label: "Scoped token", value: "true" },
        ],
      },
      { key: "email", label: "Email", type: "text", required: true, placeholder: "you@example.com" },
      { key: "apiToken", label: "API token", type: "secret", required: true },
    ],
  },
  {
    id: "confluence",
    label: "Confluence",
    scopeNote:
      "API token inherits your Atlassian account's space permissions — account needs Space View and Add Page Comments on the target space",
    fields: [
      {
        key: "siteUrl",
        label: "Site URL",
        type: "text",
        required: true,
        placeholder: "https://your-domain.atlassian.net",
      },
      {
        key: "useScopedToken",
        label: "Authentication Type",
        type: "radio",
        required: true,
        hint: 'Choose Scoped token for a token made with "Create API token with scopes", such as a service account\'s. Otherwise choose Non-scoped token.',
        options: [
          { label: "Non-scoped token", value: "false" },
          { label: "Scoped token", value: "true" },
        ],
      },
      { key: "email", label: "Email", type: "text", required: true, placeholder: "you@example.com" },
      { key: "apiToken", label: "API token", type: "secret", required: true },
    ],
  },
  {
    id: "bitbucket",
    label: "Bitbucket",
    scopeNote: "App password scopes: Account (read), Repositories (read), Pull requests (read + write)",
    fields: [
      { key: "workspace", label: "Workspace", type: "text", required: true, placeholder: "workspace id" },
      {
        key: "repos",
        label: "Repositories",
        type: "repo-list",
        required: false,
        placeholder: "repository name",
        hint: "Leave empty to allow access to any repository the token can reach — the agent will need to pass a repo name explicitly.",
      },
      { key: "email", label: "Email", type: "text", required: true, placeholder: "you@example.com" },
      { key: "apiToken", label: "API token", type: "secret", required: true },
    ],
  },
  {
    id: "gitlab",
    label: "GitLab",
    scopeNote:
      "Personal access token, or a service account token so the agent has its own GitLab identity. Use the api scope, or read_api if the agent only reads. A self-hosted GitLab must be reachable at a public address.",
    fields: [
      {
        key: "baseUrl",
        label: "GitLab URL",
        type: "text",
        required: false,
        placeholder: "https://gitlab.com",
        hint: "Leave empty for gitlab.com. For a self-hosted GitLab, enter its address.",
      },
      {
        key: "repos",
        label: "Projects",
        type: "repo-list",
        required: false,
        placeholder: "group/project",
        hint: "Leave empty to allow access to any project the token can reach — the agent will need to name a project explicitly.",
      },
      { key: "token", label: "Access token", type: "secret", required: true, placeholder: "glpat-…" },
    ],
  },
  // google_sheets and google_calendar are retired: one google_workspace credential
  // (below) covers Gmail, Calendar, Drive and Sheets through gog under a single consent.
  // gmail is separate: read-only Gmail alone, connected with one Google sign-in.
  {
    id: "google_workspace",
    label: "Google Workspace",
    authMethod: "google_oauth",
    scopeNote:
      "One Google sign-in covering the services you pick, via the gog CLI. Requires your own Google OAuth client (Web application type) — see the setup steps below.",
    oauthConnectedNote: "Google account connected",
    fields: [
      {
        key: "services",
        label: "Services",
        type: "checkbox-list",
        required: true,
        options: [
          { label: "Gmail", value: "gmail" },
          { label: "Calendar", value: "calendar" },
          { label: "Drive", value: "drive" },
          { label: "Sheets", value: "sheets" },
        ],
        hint: "Pick these before connecting — they decide what Google asks you to approve. Changing them later requires reconnecting.",
      },
      {
        key: "readOnly",
        label: "Access level",
        type: "radio",
        required: true,
        options: [
          { label: "Full access", value: "false" },
          { label: "Read-only", value: "true" },
        ],
        hint: "Read-only requests view-only scopes; Google enforces this, so writes are refused even if the agent tries.",
      },
    ],
  },
  {
    id: "gmail",
    label: "Gmail",
    authMethod: "google_oauth",
    // Not offered yet, but not dead code: one-click Gmail signs in on the deployment's
    // shared Google app, which Google has not verified, so users would get Google's
    // "unverified app" warning and the app's cap on how many people can sign in. Gmail
    // with an app password is offered instead. Drop this line once the app is verified.
    offered: false,
    scopeNote: "Read-only access to one Gmail inbox. Sign in with Google; there's nothing else to set up.",
    oauthConnectedNote: "Gmail connected",
    fields: [],
  },
  {
    id: "gmail_app_password",
    label: "Gmail (app password)",
    scopeNote:
      "Read-only access to one Gmail inbox. The agent can read mail but never send, delete or change it, and the app password is never given to the agent.",
    fields: [
      { key: "email", label: "Gmail address", type: "text", required: true, placeholder: "you@gmail.com" },
      {
        key: "appPassword",
        label: "App password",
        type: "secret",
        required: true,
        placeholder: "abcd efgh ijkl mnop",
        hint: "Create one at myaccount.google.com/apppasswords. Your Google account needs 2-Step Verification turned on.",
      },
    ],
    alwaysIsolated: {
      isolatedDescription: "The app password stays outside this Agent; Agent Barn reads the inbox for it, read-only.",
      directDescription: "An app password cannot be limited to reading, so it is never given to this Agent.",
    },
  },
  {
    id: "sharepoint",
    label: "SharePoint",
    authMethod: "microsoft_sign_in",
    scopeNote:
      "Connects through the agent's Microsoft Teams app. The agent reaches only the sites an administrator grants it, or, if you choose, everything the person who signs in can open.",
    fields: [
      {
        key: "readOnly",
        label: "Access level",
        type: "radio",
        required: true,
        options: [
          { label: "Read and write", value: "false" },
          { label: "Read-only", value: "true" },
        ],
        hint: "Choose before signing in. To change it later, pick the new level and sign in again.",
      },
    ],
  },
  {
    id: "firecrawl",
    label: "Firecrawl",
    scopeNote:
      "Optional — web search and scraping are built in, and agents use the platform's Firecrawl by default. Adding a key does not enable Firecrawl; it points this agent at your own instance instead, such as Firecrawl Cloud.",
    fields: [
      { key: "apiKey", label: "API key", type: "secret", required: true, placeholder: "fc-…" },
      {
        key: "baseUrl",
        label: "Base URL",
        type: "text",
        required: false,
        placeholder: "https://api.firecrawl.dev",
        hint: "Leave empty to use the platform's self-hosted Firecrawl.",
      },
    ],
  },
  {
    id: "pipedrive",
    label: "Pipedrive",
    scopeNote:
      "Personal API token grants full account access — no scopes to select. Domain is optional; only needed for a custom Pipedrive endpoint.",
    fields: [
      { key: "apiToken", label: "API token", type: "secret", required: true },
      {
        key: "domain",
        label: "Company domain",
        type: "text",
        required: false,
        placeholder: "aai-labs",
        hint: "Subdomain only — the part before .pipedrive.com. Leave empty to use the default api.pipedrive.com endpoint.",
      },
    ],
  },
  {
    id: "apollo",
    label: "Apollo",
    scopeNote:
      "A key only reaches the endpoints chosen when it was created, so use a master API key or give the key every endpoint the agent needs. People and organization search and enrichment also need a paid Apollo plan.",
    fields: [
      {
        key: "apiToken",
        label: "API key",
        type: "secret",
        required: true,
        hint: "Create one in Apollo under Settings → Integrations → API Keys.",
      },
    ],
  },
  {
    id: "merkys",
    label: "Merkys",
    scopeNote:
      "The agent acts as the Merkys user who owns the API key and can read only what that user can. Use a dedicated user limited to the knowledge the agent needs, rather than a personal key.",
    fields: [
      {
        key: "baseUrl",
        label: "Merkys URL",
        type: "text",
        required: true,
        fixedValue: "https://slack-chatbot.k8s.aai-labs.com",
        hint: "Agent Barn's Merkys. This address is fixed.",
      },
      {
        key: "apiKey",
        label: "API key",
        type: "secret",
        required: true,
        hint: "Create one in Merkys under API keys. It starts with cb_.",
      },
    ],
  },
];

export function isOfferedProvider(providerId: string): boolean {
  return getIntegrationProvider(providerId)?.offered !== false;
}

/** A skill can be added only when every credential it needs can be connected. */
export function isOfferedSkill(skill: { requiredProviders: string[] }): boolean {
  return skill.requiredProviders.every(isOfferedProvider);
}

export function getIntegrationProvider(id: string): IntegrationProvider | undefined {
  return INTEGRATION_PROVIDERS.find((p) => p.id === id);
}

export function expandGithubContent(content: Record<string, string | string[]>): Record<string, string | string[]> {
  const owner = typeof content.owner === "string" ? content.owner : "";
  const repos = Array.isArray(content.repos) ? content.repos : [];
  return { ...content, owner, org: owner, repos };
}

// Field keys backed by a real `bool` on the API content model, even though the
// "radio" control can only emit the strings "true"/"false" (see IntegrationField.type).
// The axios request interceptor decamelizes keys but leaves values untouched, so this
// is the one place these get converted back to real booleans before submission.
const BOOLEAN_FIELD_KEYS = new Set(["useScopedToken", "readOnly"]);

export function coerceBooleanFields(
  content: Record<string, string | string[]>,
): Record<string, string | string[] | boolean> {
  const coerced: Record<string, string | string[] | boolean> = { ...content };
  for (const key of BOOLEAN_FIELD_KEYS) {
    if (key in coerced) {
      coerced[key] = coerced[key] === "true";
    }
  }
  return coerced;
}

// True once the OAuth-based provider is connected: a Google refresh token has been
// captured, or a Microsoft sign-in has been stored.
export function isOAuthConnected(draft: IntegrationDraft): boolean {
  if (draft.content.signedIn === "true") return true;
  const token = draft.content.refreshToken;
  return typeof token === "string" && token.trim().length > 0;
}

// Providers whose credential is saved by their sign-in, not by submitting the form.
export function isSignInOnlyProvider(providerId: string): boolean {
  return getIntegrationProvider(providerId)?.authMethod === "microsoft_sign_in";
}

// True if any added integration is missing a required field — used to gate "Hire".
export function hasIncompleteIntegration(integrations: IntegrationDraft[]): boolean {
  return integrations.some((draft) => {
    if (draft.existing || isAutoConfiguredProvider(draft.provider)) return false;
    if (draft.sharedCredentialId) return false;
    const provider = getIntegrationProvider(draft.provider);
    if (!provider) return true;
    // An OAuth provider must be connected, and — for those that also collect fields
    // (google_workspace picks services before consent) — still have them filled in.
    if (provider.authMethod && !isOAuthConnected(draft)) return true;
    return provider.fields.some((f) => {
      if (!f.required || f.fixedValue !== undefined) return false;

      // If the field depends on another field, check if the condition is met
      if (f.dependsOn) {
        const dependentValue = draft.content[f.dependsOn.key];
        if (dependentValue !== f.dependsOn.value) {
          return false; // Skip validation since this field is not active
        }
      }

      const value = draft.content[f.key];
      // List-valued controls (repo-list, checkbox-list) satisfy "required" with at
      // least one entry; text-like controls need a non-blank string.
      if (f.type === "checkbox-list" || f.type === "repo-list") {
        return !Array.isArray(value) || value.length === 0;
      }
      return typeof value !== "string" || value.trim().length === 0;
    });
  });
}
