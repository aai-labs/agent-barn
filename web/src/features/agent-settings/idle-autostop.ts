// Whole days: the sweep runs once a day, so a shorter window could not be kept.
export const IDLE_AUTOSTOP_MIN_DAYS = 1;
export const IDLE_AUTOSTOP_MAX_DAYS = 90;

export function formatIdleWindow(days: number) {
  return days === 1 ? "1 day" : `${days} days`;
}

/** Why `value` is not a window of whole days from 1 to `maxDays`; null when it is, or empty. */
export function idleDaysError(value: string, maxDays = IDLE_AUTOSTOP_MAX_DAYS): string | null {
  if (value.trim() === "") return null;
  const days = Number(value);
  if (!Number.isInteger(days) || days < IDLE_AUTOSTOP_MIN_DAYS || days > maxDays) {
    return `Enter a whole number of days from ${IDLE_AUTOSTOP_MIN_DAYS} to ${maxDays}.`;
  }
  return null;
}
