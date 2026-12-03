/**
 * One message's text. Message content is untrusted: it is rendered as text only, so no
 * HTML, script or remote image in it can take effect.
 */
export function TranscriptMessageBody({ content }: { content: string }) {
  return <div className="whitespace-pre-wrap break-words">{content}</div>;
}
