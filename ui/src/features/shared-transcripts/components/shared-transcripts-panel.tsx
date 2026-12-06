"use client";

import { useDeferredValue, useState } from "react";
import { Copy, ExternalLink, Link2Off, MoreHorizontal, Pencil, RotateCcw, SearchIcon, Share2 } from "lucide-react";
import { toast } from "sonner";

import { AppErrorState } from "@/components/app-error-state";
import { Badge } from "@/components/badge";
import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { SettingsHint } from "@/components/settings/settings-hint";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Pagination } from "@/features/agents/components/pagination";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";
import { toastError } from "@/shared/toast";

import {
  SHARED_TRANSCRIPTS_PAGE_SIZE,
  useRenameSharedTranscript,
  useRestoreSharedTranscript,
  useRevokeSharedTranscript,
  useSharedTranscripts,
} from "../hooks/use-shared-transcripts";
import { useSlow } from "../hooks/use-slow";
import type { SharedTranscriptListItem, SharedTranscriptTab } from "../schemas";
import { platformLabel, shareMoment } from "../utils";

const STATUS_BADGE = {
  LIVE: { label: "Live", variant: "ok" },
  REVOKED: { label: "Revoked", variant: "neutral" },
  TAKEN_DOWN: { label: "Taken down", variant: "danger" },
  AGENT_DELETED: { label: "Agent deleted", variant: "neutral" },
} as const;

/**
 * Where the list is shown:
 * - Organization settings → Shared chats. Owners and Admins (who hold
 *   `shared_transcript.manage`, `canManage`) see every share in the Organization and can
 *   rename or revoke any of them; a Member sees and manages only their own.
 * - An Agent's Shared chats tab. Its Agent Owners (`agent.conversation.share`) see every
 *   share of that Agent and can rename or revoke any of them.
 */
export type SharedTranscriptsScope = { kind: "organization"; canManage: boolean } | { kind: "agent"; agentId: string };

export function SharedTranscriptsPanel({ scope }: { scope: SharedTranscriptsScope }) {
  const onAgent = scope.kind === "agent";
  const showSharer = onAgent || scope.canManage;
  const [page, setPage] = useState(1);
  const [tab, setTab] = useState<SharedTranscriptTab>("LIVE");
  const [search, setSearch] = useState("");
  const query = useDeferredValue(search.trim());
  const { data, isLoading, isPlaceholderData, error, refetch } = useSharedTranscripts(
    page,
    onAgent ? scope.agentId : undefined,
    { tab, query },
  );
  // The rows on screen are the previous page's, tab's or search's while the new ones load.
  const stale = isPlaceholderData;
  const slow = useSlow(isLoading || stale);
  const [renaming, setRenaming] = useState<SharedTranscriptListItem | null>(null);
  const [revoking, setRevoking] = useState<SharedTranscriptListItem | null>(null);
  const revoke = useRevokeSharedTranscript();
  const [restoring, setRestoring] = useState<SharedTranscriptListItem | null>(null);
  const restore = useRestoreSharedTranscript();

  const items = data?.items ?? [];
  const totalPages = data ? Math.max(1, Math.ceil(data.total / SHARED_TRANSCRIPTS_PAGE_SIZE)) : 1;
  // A revoke or restore can empty the last page: step back to the new last one.
  if (data && page > totalPages) setPage(totalPages);
  // Nothing shared at all, as opposed to an empty tab or search.
  const nothingShared = data !== undefined && !query && data.liveCount + data.revokedCount === 0;

  function changeTab(next: string) {
    setTab(next as SharedTranscriptTab);
    setPage(1);
  }

  async function confirmRestore() {
    if (!restoring) return;
    try {
      await restore.mutateAsync(restoring.id);
      setRestoring(null);
    } catch (failure) {
      toastError(failure);
    }
  }

  async function confirmRevoke() {
    if (!revoking) return;
    try {
      await revoke.mutateAsync(revoking.id);
      setRevoking(null);
    } catch (failure) {
      toastError(failure);
    }
  }

  return (
    <>
      <SettingsHint>
        <Share2 size={15} style={{ flexShrink: 0, marginTop: 2 }} />
        <span>
          {onAgent
            ? "Every chat with this Agent that anyone has shared. Anyone with a link can read it without signing in until it is revoked."
            : scope.canManage
              ? "Every chat shared from this organization. Anyone with a link can read it without signing in until it is revoked."
              : "The chats you have shared. Anyone with a link can read it without signing in until you revoke it."}
        </span>
      </SettingsHint>

      {error && (
        <AppErrorState
          error={error}
          title="We couldn't load shared chats"
          description="The list of shared chats is unavailable right now."
          onRetry={() => void refetch()}
          retryLabel="Retry"
        />
      )}

      {nothingShared ? (
        <div className="af-card p-8 text-center text-sm" style={{ color: "var(--ink-3)" }}>
          <p className="m-0 font-medium" style={{ color: "var(--ink)" }}>
            No shared chats yet
          </p>
          <p className="mt-1 mb-0">
            {onAgent
              ? "Use Share chat in Chat, or the share buttons in Conversations, to publish a read-only copy."
              : "Use Share chat in an Agent's chat to publish a read-only copy."}
          </p>
        </div>
      ) : (
        !error && (
          <div className="flex flex-col gap-3">
            {/* Underlined tabs on the rule above the table, as on the workflow page; search on the right. */}
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:gap-4 sm:border-b">
              <Tabs value={tab} onValueChange={changeTab} className="sm:order-first">
                <TabsList variant="line" className="h-9 w-full justify-start border-b p-0 sm:w-fit sm:border-b-0">
                  <TabsTrigger value="LIVE" className={LINE_TAB}>
                    Live <TabCount count={data?.liveCount} />
                  </TabsTrigger>
                  <TabsTrigger value="REVOKED" className={LINE_TAB}>
                    Revoked <TabCount count={data?.revokedCount} />
                  </TabsTrigger>
                </TabsList>
              </Tabs>
              <InputGroup className="order-first sm:order-last sm:mb-2 sm:ml-auto sm:w-64">
                <InputGroupAddon>
                  <SearchIcon />
                </InputGroupAddon>
                <InputGroupInput
                  type="search"
                  aria-label="Search shared chats"
                  placeholder="Search titles"
                  value={search}
                  onChange={(event) => {
                    setSearch(event.target.value);
                    setPage(1);
                  }}
                />
              </InputGroup>
            </div>

            {isLoading ? (
              <p className="m-0 py-8 text-center text-sm text-muted-foreground" aria-live="polite">
                {slow ? "Still loading shared chats. The connection may be slow." : "Loading shared chats…"}
              </p>
            ) : items.length === 0 ? (
              <p className="m-0 rounded-lg border py-8 text-center text-sm text-muted-foreground">
                {query ? `No links match “${query}”.` : tab === "LIVE" ? "No live links." : "No revoked links."}
              </p>
            ) : (
              <div
                className="overflow-hidden rounded-lg border transition-opacity data-[stale=true]:opacity-50"
                data-stale={stale}
                aria-busy={stale}
              >
                <table aria-label="Shared chats" className="w-full table-fixed border-collapse text-sm">
                  <thead className="hidden sm:table-header-group">
                    <tr className="border-b text-left text-xs text-muted-foreground">
                      <th className="px-3 py-2 font-medium">Chat</th>
                      <th className="w-36 px-3 py-2 font-medium">Shared</th>
                      <th className="w-16 px-3 py-2 text-right font-medium">Views</th>
                      <th className="w-28 px-3 py-2">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((item) => (
                      <ShareRow
                        key={item.id}
                        item={item}
                        showAgent={!onAgent}
                        showSharer={showSharer}
                        onRename={() => setRenaming(item)}
                        onRevoke={() => setRevoking(item)}
                        onRestore={() => setRestoring(item)}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {stale && (
              <p className="m-0 text-center text-xs text-muted-foreground" aria-live="polite">
                {slow ? "Still loading. The connection may be slow." : "Loading…"}
              </p>
            )}
            <Pagination page={page} totalPages={totalPages} onPageChange={setPage} />
          </div>
        )
      )}

      {renaming && <RenameDialog item={renaming} onClose={() => setRenaming(null)} />}
      <ConfirmationDialog
        open={revoking !== null}
        onOpenChange={(open) => !open && setRevoking(null)}
        title="Revoke this share link?"
        description={`Anyone who opens the link to “${revoking?.title ?? ""}” will see that it was not found, until you restore it.`}
        confirmLabel="Revoke link"
        pendingLabel="Revoking…"
        variant="destructive"
        isPending={revoke.isPending}
        onConfirm={() => void confirmRevoke()}
      />
      <ConfirmationDialog
        open={restoring !== null}
        onOpenChange={(open) => !open && setRestoring(null)}
        title="Restore this share link?"
        description={`The same link to “${restoring?.title ?? ""}” opens again, for anyone who has it.`}
        confirmLabel="Restore link"
        pendingLabel="Restoring…"
        isPending={restore.isPending}
        onConfirm={() => void confirmRestore()}
      />
    </>
  );
}

interface ShareRowProps {
  item: SharedTranscriptListItem;
  /** In Settings, where shares of many Agents are listed. */
  showAgent: boolean;
  showSharer: boolean;
  onRename: () => void;
  onRevoke: () => void;
  onRestore: () => void;
}

const LINE_TAB = "h-full flex-none border-0 px-3 group-data-horizontal/tabs:after:bottom-[-1px]";

/** A tab's count, quiet beside its name. */
function TabCount({ count }: { count: number | undefined }) {
  if (count === undefined) return null;
  return (
    <span className="rounded-full bg-muted px-1.5 py-px text-xs font-normal text-muted-foreground tabular-nums">
      {count}
    </span>
  );
}

/** One link: its title (opening it, when live), where, when and by whom, views, then Copy and a menu or Restore. */
function ShareRow({ item, showAgent, showSharer, onRename, onRevoke, onRestore }: ShareRowProps) {
  const live = item.status === "LIVE";
  const url = new URL(item.path, window.location.origin).toString();
  const { day, time } = shareMoment(item.createdAt);
  const when = `${day}, ${time}`;
  const by = showSharer ? (item.sharedByMe ? "by you" : `by ${item.sharedByDisplay}`) : null;
  const views = `${item.viewCount} ${item.viewCount === 1 ? "view" : "views"}`;
  const where = [showAgent ? item.agentName : null, platformLabel(item.platformKey), `${item.messageCount} messages`]
    .filter(Boolean)
    .join(" · ");
  const note =
    item.status === "TAKEN_DOWN"
      ? "A Platform Administrator took this link down. It can't be restored."
      : item.status === "REVOKED" && !item.canRestore
        ? item.revokedByMe
          ? "You no longer have access to share from this Agent, so you can't restore it."
          : "Someone else revoked this link. Ask an Owner, an Admin or the Agent's owner to restore it."
        : null;

  async function copy() {
    await navigator.clipboard.writeText(url);
    toast.success("Share link copied");
  }

  return (
    <tr className="border-b align-middle last:border-b-0">
      <td className="min-w-0 px-3 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          {live ? (
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="group flex min-w-0 items-center gap-1.5 font-medium underline-offset-4 hover:underline focus-visible:underline focus-visible:outline-none"
            >
              <span className="truncate" title={item.title}>
                {item.title}
              </span>
              <ExternalLink
                aria-hidden="true"
                className="size-3.5 shrink-0 text-muted-foreground group-hover:text-foreground"
              />
              <span className="sr-only">(opens in a new tab)</span>
            </a>
          ) : (
            <span className="truncate font-medium" title={item.title}>
              {item.title}
            </span>
          )}
          {!live && <Badge variant={STATUS_BADGE[item.status].variant}>{STATUS_BADGE[item.status].label}</Badge>}
        </div>
        <div className="truncate text-xs text-muted-foreground">{where}</div>
        {/* On a phone the Shared and Views columns fold into the row. */}
        <div className="truncate text-xs text-muted-foreground sm:hidden">
          {[when, views, by].filter(Boolean).join(" · ")}
        </div>
        {note && <div className="mt-0.5 text-xs text-muted-foreground">{note}</div>}
      </td>
      <td className="hidden px-3 py-2.5 sm:table-cell">
        <div className="whitespace-nowrap">{when}</div>
        {by && <div className="truncate text-xs text-muted-foreground">{by}</div>}
      </td>
      <td className="hidden px-3 py-2.5 text-right tabular-nums sm:table-cell">{item.viewCount}</td>
      <td className="w-px px-2 py-2.5 sm:w-auto">
        <div className="flex items-center justify-end gap-0.5">
          {live && (
            <>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                title="Copy link"
                aria-label={`Copy link to ${item.title}`}
                onClick={() => void copy().catch((failure) => toastError(failure, "Could not copy the link"))}
              >
                <Copy />
              </Button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button type="button" variant="ghost" size="icon-sm" aria-label={`More actions for ${item.title}`}>
                    <MoreHorizontal />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onSelect={onRename}>
                    <Pencil /> Rename
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem variant="destructive" onSelect={onRevoke}>
                    <Link2Off /> Revoke…
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </>
          )}
          {item.canRestore && (
            <Button type="button" variant="outline" size="sm" aria-label={`Restore ${item.title}`} onClick={onRestore}>
              <RotateCcw /> Restore
            </Button>
          )}
        </div>
      </td>
    </tr>
  );
}

function RenameDialog({ item, onClose }: { item: SharedTranscriptListItem; onClose: () => void }) {
  const [title, setTitle] = useState(item.title);
  const rename = useRenameSharedTranscript();
  const trimmed = title.trim();

  async function save() {
    await rename.mutateAsync({ id: item.id, title: trimmed });
    onClose();
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Rename shared chat</DialogTitle>
          <DialogDescription>The title is the only part of a shared chat that can change.</DialogDescription>
        </DialogHeader>
        <Field>
          <FieldLabel htmlFor="shared-transcript-rename">Title</FieldLabel>
          <Input
            id="shared-transcript-rename"
            value={title}
            maxLength={200}
            onChange={(event) => setTitle(event.target.value)}
          />
          {rename.isError && (
            <FieldDescription role="alert" className="text-destructive">
              {getErrorDisplay(rename.error).description}
            </FieldDescription>
          )}
        </Field>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={!trimmed || trimmed === item.title || rename.isPending}
            onClick={() => void save().catch(() => {})}
          >
            {rename.isPending ? "Saving…" : "Save title"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
