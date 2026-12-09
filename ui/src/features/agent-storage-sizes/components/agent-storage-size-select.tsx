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
 */
export function AgentStorageSizeSelect({
  sizes,
  value,
  onChange,
  unavailable,
  disabled = false,
}: {
  sizes: AgentStorageSizeOption[];
  value: string;
  onChange: (size: AgentStorageSizeOption) => void;
  unavailable?: AgentStorageSizeOption | null;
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
          {sizes.map((size) => (
            <SelectItem key={size.id} value={size.id}>
              {describeStorageSize(size)}
              {size.isDefault ? " (default)" : ""}
            </SelectItem>
          ))}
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
