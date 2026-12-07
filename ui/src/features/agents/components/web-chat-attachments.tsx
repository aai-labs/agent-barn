"use client";

import { useMemo } from "react";
import type { AttachmentAdapter } from "@assistant-ui/react";
import { DownloadIcon, PaperclipIcon } from "lucide-react";

import { useArtifactDownload, useArtifactStorage, useArtifactUpload } from "@/features/artifacts/hooks/use-artifacts";
import type { Artifact } from "@/features/artifacts/schemas";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { formatBytes } from "@/features/resource-usage/format";
import { api } from "@/shared/api";

import type { WebChatAttachment } from "../schemas";

export const WEB_CHAT_ATTACHMENT_LIMIT = 10;

/** Uploads each file to the Agent's storage as it is added; undefined while that storage is not ready. */
export function useWebChatAttachmentAdapter(agentId: string): AttachmentAdapter | undefined {
  const { storage } = useArtifactStorage(agentId);
  const { mutateAsync: upload } = useArtifactUpload(agentId);
  const base = `${useOrganizationApiBase()}/agents/${agentId}/artifacts`;
  const ready = storage.data?.state === "READY";

  return useMemo(() => {
    if (!ready) return undefined;
    const uploads = new Map<string, Promise<Artifact>>();
    return {
      accept: "*",
      async *add({ file }) {
        if (uploads.size >= WEB_CHAT_ATTACHMENT_LIMIT) {
          throw new Error(`Attach at most ${WEB_CHAT_ATTACHMENT_LIMIT} files to one message`);
        }
        const attachment = {
          id: crypto.randomUUID(),
          type: "file",
          name: file.name,
          contentType: file.type || "application/octet-stream",
          file,
        };
        const uploading = upload(file);
        uploads.set(attachment.id, uploading);
        yield { ...attachment, status: { type: "running", reason: "uploading", progress: 0 } };
        await uploading;
        yield { ...attachment, status: { type: "requires-action", reason: "composer-send" } };
      },
      async send(attachment) {
        const artifact = await uploads.get(attachment.id);
        if (!artifact) throw new Error(`${attachment.name} did not upload`);
        uploads.delete(attachment.id);
        return { ...attachment, id: artifact.id, status: { type: "complete" }, content: [] };
      },
      async remove(attachment) {
        const uploading = uploads.get(attachment.id);
        uploads.delete(attachment.id);
        const artifact = await uploading?.catch(() => undefined);
        if (artifact) await api.delete(`${base}/${artifact.id}`).catch(() => undefined);
      },
    } satisfies AttachmentAdapter;
  }, [ready, upload, base]);
}

export function WebChatMessageAttachments({
  agentId,
  attachments,
}: {
  agentId: string;
  attachments: WebChatAttachment[];
}) {
  const download = useArtifactDownload(agentId);
  return (
    <ul className="mt-2 flex flex-wrap justify-end gap-1.5" aria-label="Attached files">
      {attachments.map((file) => (
        <li key={file.id}>
          {file.available ? (
            <button
              type="button"
              className="border-border/60 bg-background hover:bg-muted flex max-w-60 items-center gap-1.5 rounded-lg border px-2 py-1 text-xs"
              title={`Download ${file.filename}`}
              aria-label={`Download ${file.filename}`}
              disabled={download.isPending}
              onClick={() => download.mutate(file.id)}
            >
              <PaperclipIcon className="size-3.5 shrink-0" />
              <span className="truncate">{file.filename}</span>
              <span className="text-muted-foreground shrink-0">{formatBytes(file.size)}</span>
              <DownloadIcon className="text-muted-foreground size-3 shrink-0" />
            </button>
          ) : (
            <span
              className="border-border/60 text-muted-foreground flex max-w-60 items-center gap-1.5 rounded-lg border border-dashed px-2 py-1 text-xs"
              title={`${file.filename} has expired or was deleted`}
            >
              <PaperclipIcon className="size-3.5 shrink-0" />
              <span className="truncate line-through">{file.filename}</span>
              <span className="shrink-0">Unavailable</span>
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}
