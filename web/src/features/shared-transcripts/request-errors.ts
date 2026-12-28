import { ApiError } from "@/shared/api/error/errors";

/**
 * Whether trying a failed request again may work: no answer at all (offline, a timeout),
 * a timeout or rate limit, or a server error. A refusal (400, 403, 404) would only repeat.
 */
export function isRetryable(error: unknown): boolean {
  if (!(error instanceof ApiError)) return true;
  return error.status === 0 || error.status === 408 || error.status === 429 || error.status >= 500;
}

/** No answer came back: offline, a timeout or a dropped connection. */
export function isNoResponse(error: unknown): boolean {
  return error instanceof ApiError && error.status === 0;
}
