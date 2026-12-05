/** The list endpoint as the API answers it: one tab, searched by title, one page of it, with both counts. */
export function listResponse(items: Record<string, unknown>[], url: URL) {
  const q = (url.searchParams.get("q") ?? "").trim().toLowerCase();
  const found = items.filter((item) => String(item.title).toLowerCase().includes(q));
  const live = found.filter((item) => item.status === "LIVE");
  const revoked = found.filter((item) => item.status !== "LIVE");
  const tab = url.searchParams.get("status");
  const shown = tab === "LIVE" ? live : tab === "REVOKED" ? revoked : found;
  const page = Number(url.searchParams.get("page") ?? "1");
  const pageSize = Number(url.searchParams.get("page_size") ?? "25");
  return {
    page,
    page_size: pageSize,
    total: shown.length,
    items: shown.slice((page - 1) * pageSize, page * pageSize),
    live_count: live.length,
    revoked_count: revoked.length,
  };
}
