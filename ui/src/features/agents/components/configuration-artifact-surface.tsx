"use client";

import { useState } from "react";

import { Textarea } from "@/components/ui/textarea";
import type { TemplateFileKey } from "@/features/templates/utils";
import { PlatformTemplateArtifactTabs } from "@/features/templates/components/platform-template-artifact-tabs";

import type { Snapshot } from "./agent-configuration-utils";

export function ConfigurationArtifactSurface({
  snapshot,
  editable = false,
  values,
  onChange,
  openFile,
  onOpenFile,
}: {
  snapshot: Snapshot;
  editable?: boolean;
  values?: Partial<Record<TemplateFileKey, string>>;
  onChange?: (artifact: TemplateFileKey, value: string) => void;
  openFile?: TemplateFileKey;
  onOpenFile?: (artifact: TemplateFileKey) => void;
}) {
  const [ownFile, setOwnFile] = useState<TemplateFileKey>("soulMd");
  const selectedArtifact = openFile ?? ownFile;

  return (
    <PlatformTemplateArtifactTabs
      value={selectedArtifact}
      onValueChange={onOpenFile ?? setOwnFile}
      renderContent={({ key, label }) => {
        const isSelected = key === selectedArtifact;
        const content =
          isSelected && editable ? values?.[key] ?? snapshot[key] : snapshot[key];

        return (
          <Textarea
            aria-label={`${label} content`}
            value={content}
            readOnly={!editable}
            onChange={
              isSelected && editable
                ? (event) => onChange?.(key, event.target.value)
                : undefined
            }
            rows={18}
            className={`min-h-[24rem] resize-y font-mono text-[0.8rem] leading-[1.55]${
              editable ? "" : " bg-[var(--bg-soft)]"
            }`}
          />
        );
      }}
    />
  );
}
