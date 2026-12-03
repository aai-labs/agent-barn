import { TranscriptUnavailable } from "@/features/shared-transcripts/components/public-transcript";

export default function SharedTranscriptNotFound() {
  return <TranscriptUnavailable busy={false} />;
}
