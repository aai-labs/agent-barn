"use client";

import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

import type { AgentStorageSizeOption } from "../schemas";
import { describeStorageSize } from "../utils";

/**
 * Pick one of the storage sizes an Organization may choose. `unavailable` is a size an Agent
 * is still on but that can no longer be chosen, shown so the current value reads truthfully.
 * Sizes below `minimumBytes`, what the Agent already has, are shown but can't be picked, since
 * storage only grows.
 */
export function AgentStorageSizeSelect({
  sizes,
  value,
  onChange,
  unavailable,
  minimumBytes,
  disabled = false,
}: {
  sizes: AgentStorageSizeOption[];
  value: string;
  onChange: (size: AgentStorageSizeOption) => void;
  unavailable?: AgentStorageSizeOption | null;
  minimumBytes?: number | null;
  disabled?: boolean;
}) {
  return (
    <Select
      value={value}
      disabled={disabled}
      onValueChange={(id) => {
        const size = sizes.find((candidate) => candidate.id === id);
        if (size) onChange(size);
      }}
    >
      <SelectTrigger aria-label="Storage" className="w-full">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectGroup>
          {sizes.map((size) => {
            const tooSmall = minimumBytes != null && size.storageBytes < minimumBytes && size.id !== value;
            return (
              <SelectItem key={size.id} value={size.id} disabled={tooSmall}>
                {describeStorageSize(size)}
                {size.isDefault ? " (default)" : ""}
                {tooSmall ? " (smaller than it has)" : ""}
              </SelectItem>
            );
          })}
          {unavailable && (
            <SelectItem value={unavailable.id} disabled>
              {describeStorageSize(unavailable)} (no longer offered)
            </SelectItem>
          )}
        </SelectGroup>
      </SelectContent>
    </Select>
  );
}
