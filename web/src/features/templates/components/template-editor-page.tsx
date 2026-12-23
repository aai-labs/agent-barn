import { ArrowLeft } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";

import { useTemplateLineages } from "../hooks/use-template-lineages";
import { templateDetailLink, templatesListLink, type TemplateScopeRef } from "../scope";
import { TemplateEditor } from "./template-editor";
import { useNavigate, useParams } from "@tanstack/react-router";

export function TemplateEditorPage({
  scope,
  templateKey,
  isNew = false,
  canManage = true,
}: {
  scope: TemplateScopeRef;
  templateKey?: string;
  isNew?: boolean;
  canManage?: boolean;
}) {
  const navigate = useNavigate();
  const params = useParams({ strict: false });
  const orgId = typeof params?.orgId === "string" ? params.orgId : null;
  const list = templatesListLink(scope, orgId);
  const { lineages, isLoading, error, refetch } = useTemplateLineages(scope, !isNew);
  const lineage = isNew ? null : (lineages.find((candidate) => candidate.templateKey === templateKey) ?? null);

  if (!isNew && isLoading) {
    return (
      <div>
        <div className="af-card px-6 py-8 animate-pulse">
          <div className="h-6 w-56 rounded-md mb-3" style={{ background: "var(--bg-soft)" }} />
          <div className="h-3 w-72 rounded-md" style={{ background: "var(--bg-soft)" }} />
        </div>
      </div>
    );
  }

  if (!isNew && error) {
    return (
      <AppErrorState
        error={error}
        title="We couldn't load this template"
        description="The template editor is unavailable right now."
        onRetry={() => void refetch()}
        retryLabel="Retry template"
      />
    );
  }

  if (!isNew && !lineage) {
    return (
      <div>
        <div className="af-card px-6 py-8">
          <div className="font-semibold text-[16px] mb-1" style={{ color: "var(--ink)" }}>
            Template not found
          </div>
          <p className="text-[13.5px] mb-5" style={{ color: "var(--ink-3)" }}>
            This template lineage may have been removed or is not available to your account.
          </p>
          <button
            className="inline-flex items-center gap-1.5 text-[0.8125rem] px-2 py-1 -ml-2 rounded-lg hover:bg-[var(--bg-soft)] transition-colors"
            style={{ color: "var(--ink-3)" }}
            onClick={() => void navigate(list)}
          >
            <ArrowLeft size={14} /> Back to templates
          </button>
        </div>
      </div>
    );
  }

  return (
    <TemplateEditor
      scope={scope}
      canManage={canManage}
      isNew={isNew}
      templateKey={isNew ? null : (templateKey ?? null)}
      lineage={lineage}
      onClose={() => void navigate(list)}
      onCreated={(createdTemplateKey) =>
        void navigate({ ...templateDetailLink(scope, orgId, createdTemplateKey), replace: true })
      }
      onChanged={() => void refetch()}
    />
  );
}
