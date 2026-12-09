const MAX_RETURN_PATH_LENGTH = 2048;

/** A path on this web app to return to after logging in, or null for anything that could leave it. */
export function safeReturnPath(path: string | null | undefined): string | null {
  if (
    !path ||
    path.length > MAX_RETURN_PATH_LENGTH ||
    !path.startsWith("/") ||
    path.startsWith("//") ||
    path.includes("\\") ||
    Array.from(path).some((character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127)
  ) {
    return null;
  }
  return path;
}

export function loginPathReturningTo(path: string): string {
  const returnPath = safeReturnPath(path);
  return returnPath ? `/login?next=${encodeURIComponent(returnPath)}` : "/login";
}
