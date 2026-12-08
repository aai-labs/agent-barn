"use client";

import { useCallback, useMemo, useState } from "react";
import { type Attachment as ComposerAttachment, type AttachmentAdapter, AttachmentPrimitive } from "@assistant-ui/react";
import { File as FileIcon, XIcon } from "lucide-react";

import {
  Attachment,
  AttachmentAction,
  AttachmentActions,
  AttachmentContent,
  AttachmentDescription,
  AttachmentGroup,
  AttachmentMedia,
  AttachmentTitle,
  AttachmentTrigger,
} from "@/components/ui/attachment";
import { getFileKind } from "@/features/artifacts/components/file-type-icon";
import { useArtifactDownload, useArtifactStorage, useArtifactUpload } from "@/features/artifacts/hooks/use-artifacts";
import type { Artifact } from "@/features/artifacts/schemas";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { formatBytes } from "@/features/resource-usage/format";
import { api } from "@/shared/api";

import type { WebChatAttachment } from "../schemas";

export const WEB_CHAT_ATTACHMENT_LIMIT = 10;

export interface WebChatAttachments {
  /** Uploads each file to the Agent's storage as it is added; undefined while that storage is not ready. */
  adapter: AttachmentAdapter | undefined;
  /** The uploaded file ids for a message's attachments, which the composer no longer holds once it sends them. */
  takeArtifactIds: (attachments: readonly { id: string }[]) => Promise<string[]>;
}

export function useWebChatAttachments(agentId: string): WebChatAttachments {
  const { storage } = useArtifactStorage(agentId);
  const { mutateAsync: upload } = useArtifactUpload(agentId);
  const base = `${useOrganizationApiBase()}/agents/${agentId}/artifacts`;
  const ready = storage.data?.state === "READY";
  const [uploads] = useState(() => new Map<string, Promise<Artifact>>());

  const takeArtifactIds = useCallback(
    async (attachments: readonly { id: string }[]) => {
      const artifacts = await Promise.all(attachments.map((attachment) => uploads.get(attachment.id)));
      for (const attachment of attachments) uploads.delete(attachment.id);
      return artifacts.map((artifact) => {
        if (!artifact) throw new Error("A file was sent before it uploaded");
        return artifact.id;
      });
    },
    [uploads],
  );

  const adapter = useMemo(() => {
    if (!ready) return undefined;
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
        return { ...attachment, status: { type: "complete" }, content: [] };
      },
      async remove(attachment) {
        const uploading = uploads.get(attachment.id);
        uploads.delete(attachment.id);
        const artifact = await uploading?.catch(() => undefined);
        if (artifact) await api.delete(`${base}/${artifact.id}`).catch(() => undefined);
      },
    } satisfies AttachmentAdapter;
  }, [ready, upload, base, uploads]);

  return { adapter, takeArtifactIds };
}

function FileKindIcon({ filename, contentType }: { filename: string; contentType: string }) {
  const Icon = getFileKind({ filename, contentType })?.icon ?? FileIcon;
  return <Icon aria-hidden="true" />;
}

export function WebChatComposerAttachment({ attachment }: { attachment: ComposerAttachment }) {
  const { status } = attachment;
  const state = status.type === "running" ? "uploading" : status.type === "incomplete" ? "error" : "done";
  const detail =
    status.type === "running"
      ? "Uploading…"
      : status.type === "incomplete"
        ? "Upload failed"
        : attachment.file
          ? formatBytes(attachment.file.size)
          : undefined;
  return (
    <Attachment
      size="sm"
      state={state}
      className="max-w-60"
      title={status.type === "incomplete" && status.message ? status.message : attachment.name}
    >
      <AttachmentMedia>
        <FileKindIcon filename={attachment.name} contentType={attachment.contentType ?? ""} />
      </AttachmentMedia>
      <AttachmentContent>
        <AttachmentTitle>{attachment.name}</AttachmentTitle>
        {detail && <AttachmentDescription>{detail}</AttachmentDescription>}
      </AttachmentContent>
      <AttachmentActions>
        <AttachmentPrimitive.Remove asChild>
          <AttachmentAction aria-label={`Remove ${attachment.name}`}>
            <XIcon />
          </AttachmentAction>
        </AttachmentPrimitive.Remove>
      </AttachmentActions>
    </Attachment>
  );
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
    <AttachmentGroup role="list" aria-label="Attached files" className="mt-2 flex-wrap justify-end overflow-visible">
      {attachments.map((file) => (
        <Attachment
          key={file.id}
          role="listitem"
          size="sm"
          state={file.available ? "done" : "idle"}
          className="max-w-60"
          title={file.available ? file.filename : `${file.filename} has expired or was deleted`}
        >
          <AttachmentMedia>
            <FileKindIcon filename={file.filename} contentType={file.contentType} />
          </AttachmentMedia>
          <AttachmentContent className="text-left">
            <AttachmentTitle>{file.filename}</AttachmentTitle>
            <AttachmentDescription>{file.available ? formatBytes(file.size) : "Unavailable"}</AttachmentDescription>
          </AttachmentContent>
          {file.available && (
            <AttachmentTrigger
              aria-label={`Download ${file.filename}`}
              disabled={download.isPending}
              onClick={() => download.mutate(file.id)}
            />
          )}
        </Attachment>
      ))}
    </AttachmentGroup>
  );
}
