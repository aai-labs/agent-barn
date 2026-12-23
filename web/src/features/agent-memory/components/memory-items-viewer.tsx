import { useState, type FormEvent } from "react";

import { AppErrorState } from "@/components/app-error-state";
import { Pagination } from "@/features/agents/components/pagination";
import type { Agent } from "@/features/agents/schemas";
import { canAgent } from "@/features/agents/utils";
import { formatDate } from "@/shared/date";

import { useMemoryItems } from "../hooks/use-memory-items";
import type { MemoryItem } from "../schemas";
import { LONG_TERM_MEMORY_LABEL, MEMORY_ITEMS_PAGE_SIZE, MEMORY_TYPE_LABEL, ORGANIZATION_MEMORY_LABEL } from "../utils";
import { BuiltInMemoryNotice, MemoryStateBadge } from "./memory-layers";
import { Link } from "@/shared/link";
import { agentConfigurationLink } from "@/features/agents/links";

function Pill({ children, tone = "plain" }: { children: string; tone?: "plain" | "shared" }) {
  return (
    <span
      className="inline-flex items-center rounded-full px-2 py-0.5 text-[0.72rem] font-medium"
      style={{
        background: tone === "shared" ? "var(--accent-soft)" : "var(--bg-soft)",
        border: "1px solid var(--line)",
        color: "var(--ink-3)",
      }}
    >
      {children}
    </span>
  );
}

function MemoryRow({ item }: { item: MemoryItem }) {
  return (
    <li className="px-0 py-3.5" style={{ borderBottom: "1px solid var(--line)" }}>
      <div className="mb-1.5 flex flex-wrap items-center gap-2">
        <Pill>{MEMORY_TYPE_LABEL[item.type]}</Pill>
        {item.shared ? <Pill tone="shared">{`Shared · ${ORGANIZATION_MEMORY_LABEL}`}</Pill> : <Pill>Private</Pill>}
        <span className="text-[0.78rem]" style={{ color: "var(--ink-4)" }}>
          {item.mentionedAt ? `Mentioned ${formatDate(item.mentionedAt)}` : "No date recorded"}
        </span>
      </div>
      {/* Rendered as text, never markup: memory content comes from conversations. */}
      <p className="m-0 whitespace-pre-wrap break-words text-[0.9rem] leading-relaxed" style={{ color: "var(--ink)" }}>
        {item.text}
      </p>
    </li>
  );
}

/**
 * Shared human viewer; callers supply either Agent activity permission or
 * Organization memory administration permission. Agent grants do not govern this list.
 */
export function MemoryItemsViewer({ agent, enabled }: { agent?: Agent; enabled: boolean }) {
  const organization = !agent;
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const { items, total, isLoading, isFetching, error, refetch } = useMemoryItems(agent?.id, {
    search,
    page,
    enabled,
  });

  if (!enabled) return null;

  const totalPages = Math.max(1, Math.ceil(total / MEMORY_ITEMS_PAGE_SIZE));
  // With long-term memory off and nothing saved there is nothing to search, and the
  // viewer is mostly telling people where the Agent's memory actually lives.
  const longTermIsOff = Boolean(agent) && !agent?.memoryEnabled;
  const nothingSaved = !isLoading && !error && items.length === 0 && !search && page === 1;
  const showFullBuiltInNotice = longTermIsOff && nothingSaved;

  function submitSearch(event: FormEvent) {
    event.preventDefault();
    setSearch(searchInput.trim());
    setPage(1);
  }

  return (
    <section aria-label="Saved memories">
      {agent && (
        <div className="mb-5 flex flex-col gap-4">
          <BuiltInMemoryNotice agent={agent} variant={showFullBuiltInNotice ? "card" : "line"} />
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="m-0 text-[0.9rem] font-semibold" style={{ color: "var(--ink)" }}>
              {LONG_TERM_MEMORY_LABEL}
            </h2>
            <MemoryStateBadge label={agent.memoryEnabled ? "On" : "Off"} active={agent.memoryEnabled} />
          </div>
        </div>
      )}
      {!showFullBuiltInNotice && (
        <p className="mb-4 mt-0 max-w-3xl text-[0.84rem] leading-relaxed" style={{ color: "var(--ink-3)" }}>
          {organization
            ? "Shared memories saved for this Organization by its Agents. Private Agent memories are excluded. Revoking an Agent's access keeps previously saved memories. This list is read-only."
            : `${agent.name}'s private memories, followed by Organization Memory when it has Read only or Read and write access. Revoking that permission hides all Organization Memory here, including its own shared contributions. Shared records remain on the Organization Memory page. This list is read-only.`}
          {!organization && !agent.memoryEnabled && " Saved history stays available while memory is off."}
        </p>
      )}

      {!showFullBuiltInNotice && (
        <form className="mb-4 flex items-center gap-2.5" role="search" onSubmit={submitSearch}>
          <input
            className="af-input flex-1"
            type="search"
            placeholder="Search saved memories…"
            aria-label="Search saved memories"
            maxLength={200}
            value={searchInput}
            onChange={(event) => setSearchInput(event.target.value)}
          />
          <button type="submit" className="af-btn">
            Search
          </button>
          {search && (
            <button
              type="button"
              className="af-btn af-btn-ghost"
              onClick={() => {
                setSearchInput("");
                setSearch("");
                setPage(1);
              }}
            >
              Clear
            </button>
          )}
        </form>
      )}

      {isLoading && (
        <div className="py-8 text-center text-[13px]" style={{ color: "var(--ink-3)" }}>
          Loading memories…
        </div>
      )}

      {error && (
        <AppErrorState
          error={error}
          title={organization ? "We couldn't load Organization Memory" : "We couldn't load this Agent's memories"}
          description="Saved memories are unavailable right now."
          onRetry={() => {
            void refetch();
          }}
          retryLabel="Retry"
          className="min-h-0 p-0"
        />
      )}

      {!isLoading && !error && items.length === 0 && (
        <div
          className="flex flex-col items-center justify-center rounded-2xl py-10 text-center"
          style={{ border: "1px dashed var(--line-strong)", color: "var(--ink-3)" }}
        >
          <div className="mb-1 text-[0.9375rem] font-medium" style={{ color: "var(--ink)" }}>
            {page > 1
              ? "No memories on this page"
              : search
                ? "No saved memories match"
                : longTermIsOff
                  ? "Long-term memory is off"
                  : "Nothing saved yet"}
          </div>
          <div className="text-[0.844rem]">
            {page > 1
              ? "Saved memories may have changed. Return to a previous page."
              : search
                ? "Try a different search."
                : organization
                  ? "Agents with Read and write access can explicitly save Organization Memory."
                  : agent.memoryEnabled
                    ? `${agent.name} saves memories as it talks with people.`
                    : `${agent.name} still remembers through its built-in memory. Turn on long-term memory to also save facts outside the Agent's disk, search them here, and share them with other Agents.`}
          </div>
          {agent && longTermIsOff && !search && page === 1 && canAgent(agent, "agent.memory.manage") && (
            <Link
              {...agentConfigurationLink(agent.organizationId, agent.id, "memory")}
              className="af-btn af-btn-primary mt-4"
            >
              Turn on in Configuration
            </Link>
          )}
        </div>
      )}

      {!error && items.length > 0 && (
        <>
          <div className="mb-1 text-[0.78rem]" style={{ color: "var(--ink-4)" }} aria-live="polite">
            {total} {total === 1 ? "memory" : "memories"}
            {isFetching ? " · Updating…" : ""}
          </div>
          <ul className="m-0 list-none p-0">
            {items.map((item) => (
              <MemoryRow key={item.id} item={item} />
            ))}
          </ul>
        </>
      )}
      {!error && !isLoading && (items.length > 0 || page > 1) && (
        <div className="pt-4">
          <Pagination page={page} totalPages={Math.max(page, totalPages)} onPageChange={setPage} />
        </div>
      )}
    </section>
  );
}
