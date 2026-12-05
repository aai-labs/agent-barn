import { createHash } from "node:crypto";

/**
 * Rendered Share Link documents, kept in this server's memory so a popular or very long
 * transcript is rendered once rather than on every view. A snapshot never changes except
 * its title, and the key covers everything the document is built from, so an entry is
 * never stale: a rename simply makes a new key. Least recently used entries go first.
 */
const MAX_ENTRIES = 32;
const MAX_BYTES = 64 * 1024 * 1024;

type Rendered = { html: string; policy: string[] };

// Each entry keeps its size in UTF-8 bytes, so non-Latin text is counted at its real cost.
const entries = new Map<string, { rendered: Rendered; size: number }>();
let bytes = 0;
const rendering = new Map<string, Promise<Rendered>>();

export function renderCacheKey(parts: unknown): string {
  return createHash("sha256").update(JSON.stringify(parts)).digest("hex");
}

export async function cachedRender(key: string, render: () => Promise<Rendered>): Promise<Rendered> {
  const hit = entries.get(key);
  if (hit) {
    entries.delete(key);
    entries.set(key, hit);
    return hit.rendered;
  }
  // Readers who miss the same key at once wait for one render rather than each starting one.
  const running = rendering.get(key);
  if (running) return running;
  const pending = render();
  rendering.set(key, pending);
  try {
    const rendered = await pending;
    keep(key, rendered);
    return rendered;
  } finally {
    rendering.delete(key);
  }
}

function keep(key: string, rendered: Rendered): void {
  const size = Buffer.byteLength(rendered.html);
  if (size > MAX_BYTES / 4) return;
  entries.set(key, { rendered, size });
  bytes += size;
  for (const [oldest, value] of entries) {
    if (entries.size <= MAX_ENTRIES && bytes <= MAX_BYTES) break;
    entries.delete(oldest);
    bytes -= value.size;
  }
}
