import { Component, lazy, Suspense, type ReactNode } from "react";

import { markdownIsCheap } from "../markdown-cost";

// Loaded on its own, so the page shows its text before the markdown renderer arrives.
const TranscriptMarkdown = lazy(() =>
  import("../transcript-markdown").then((module) => ({ default: module.TranscriptMarkdown })),
);

/**
 * One message's body on the Share Link page: shown as written until the markdown renderer
 * arrives, then rendered. A message too costly to render, or one that fails to, stays as
 * written.
 */
export function MessageBody({ content }: { content: string }) {
  const plain = <p className="plain">{content}</p>;
  if (!markdownIsCheap(content)) return plain;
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
