"use client";

import { Component, lazy, Suspense, useSyncExternalStore, type ReactNode } from "react";

import { markdownIsCheap } from "../transcript-markdown";

// Loaded on its own, so the page shows its text before the markdown renderer arrives.
const TranscriptMarkdown = lazy(() =>
  import("../transcript-markdown").then((module) => ({ default: module.TranscriptMarkdown })),
);

const noSubscription = () => () => {};

/**
 * One message's body on the Share Link page. The server sends it as plain text, so the
 * page reads without script and the server never parses markdown; once the page runs in
 * the reader's browser, the markdown is rendered there. A message too costly to render,
 * or one that fails to, stays as written.
 */
export function MessageBody({ content }: { content: string }) {
  // False on the server and while hydrating, true after: the first render matches the server's.
  const inBrowser = useSyncExternalStore(
    noSubscription,
    () => true,
    () => false,
  );
  const plain = <p className="plain">{content}</p>;
  if (!inBrowser || !markdownIsCheap(content)) return plain;
  return (
    <ShowAsWritten fallback={plain}>
      <Suspense fallback={plain}>
        {/* Fades in over the plain text it replaces, so the switch doesn't jump. */}
        <div className="rendered">
          <TranscriptMarkdown content={content} />
        </div>
      </Suspense>
    </ShowAsWritten>
  );
}

/** Shows `fallback` if rendering its children throws (nested too deep for the stack). */
class ShowAsWritten extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}
