/**
 * How a schedule is shown and picked without cron: a repeat (every few minutes or hours, daily,
 * weekdays, or weekly on chosen days) at a time in the viewer's own timezone.
 *
 * Runtimes list a schedule as `every <n>m|h|d`, a five-field cron expression, or, on OpenClaw, a
 * cron followed by the job's own zone: `0 9 * * 1-5 (Europe/Berlin)`. A cron without a zone runs
 * on the Agent's clock, which is UTC. OpenClaw keeps a zone per job, so a picked time is saved in
 * the viewer's zone. Hermes has none, so the time is converted to UTC with today's offset, and a
 * zone that changes its clocks drifts by an hour across the change.
 */

export type Repeat =
  | { kind: "minutes"; every: number }
  | { kind: "hours"; every: number }
  | { kind: "daily"; time: string }
  | { kind: "weekdays"; time: string }
  // Days of the week, 0 for Sunday.
  | { kind: "weekly"; days: number[]; time: string };

export const AGENT_CLOCK_ZONE = "UTC";
const WEEKDAYS = [1, 2, 3, 4, 5];
const DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

export function viewerZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** How far `zone` is ahead of UTC at `at`, in minutes. */
function offsetMinutes(zone: string, at: Date): number {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: zone,
    hourCycle: "h23",
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "numeric",
    minute: "numeric",
  }).formatToParts(at);
  const part = (type: string) => Number(parts.find((item) => item.type === type)?.value);
  const wall = Date.UTC(part("year"), part("month") - 1, part("day"), part("hour"), part("minute"));
  return Math.round((wall - Math.floor(at.getTime() / 60_000) * 60_000) / 60_000);
}

/** True when `zone` changes its clocks during the year. */
export function changesClocks(zone: string, now = new Date()): boolean {
  const year = now.getUTCFullYear();
  return offsetMinutes(zone, new Date(Date.UTC(year, 0, 1))) !== offsetMinutes(zone, new Date(Date.UTC(year, 6, 1)));
}

/** A time of day and its days, moved from one zone's wall clock to another's, at today's offsets. */
function moveZone(
  minuteOfDay: number,
  days: number[] | null,
  from: string,
  to: string,
  now: Date,
): { minuteOfDay: number; days: number[] | null } {
  const total = minuteOfDay - offsetMinutes(from, now) + offsetMinutes(to, now);
  const dayShift = Math.floor(total / 1440);
  return {
    minuteOfDay: total - dayShift * 1440,
    days: days && [...new Set(days.map((day) => (((day + dayShift) % 7) + 7) % 7))].sort((a, b) => a - b),
  };
}

function toTime(minuteOfDay: number): string {
  return `${String(Math.floor(minuteOfDay / 60)).padStart(2, "0")}:${String(minuteOfDay % 60).padStart(2, "0")}`;
}

function fromTime(time: string): number {
  const [hour, minute] = time.split(":").map(Number);
  return hour * 60 + minute;
}

function dayList(field: string): number[] | null {
  if (field === "*") return null;
  const days = new Set<number>();
  for (const item of field.split(",")) {
    const range = /^(\d)(?:-(\d))?$/.exec(item);
    if (!range) return null;
    const start = Number(range[1]);
    const end = range[2] === undefined ? start : Number(range[2]);
    if (start > 7 || end > 7 || end < start) return null;
    for (let day = start; day <= end; day += 1) days.add(day % 7);
  }
  return [...days].sort((a, b) => a - b);
}

function sameDays(days: number[], wanted: number[]): boolean {
  return days.length === wanted.length && days.every((day, index) => day === wanted[index]);
}

/** The repeat a listed schedule is, in the viewer's zone; null when it is not one the picker makes. */
export function readSchedule(text: string, zone: string, now = new Date()): Repeat | null {
  const every = /^every ([1-9]\d*)([mhd])$/.exec(text);
  if (every) {
    const count = Number(every[1]);
    // OpenClaw lists a whole number of days, such as 24 hours, as `every 1d`.
    if (every[2] === "d") return { kind: "hours", every: count * 24 };
    if (every[2] === "h") return { kind: "hours", every: count };
    return count % 60 === 0 ? { kind: "hours", every: count / 60 } : { kind: "minutes", every: count };
  }
  const cron = /^(\d{1,2}) (\d{1,2}) \* \* (\S+)(?: \(([^()]+)\))?$/.exec(text);
  if (!cron) return null;
  const [minute, hour] = [Number(cron[1]), Number(cron[2])];
  if (minute > 59 || hour > 23) return null;
  const listed = dayList(cron[3]);
  if (cron[3] !== "*" && listed === null) return null;
  const moved = moveZone(hour * 60 + minute, listed, cron[4] ?? AGENT_CLOCK_ZONE, zone, now);
  const time = toTime(moved.minuteOfDay);
  if (moved.days === null || moved.days.length === 7) return { kind: "daily", time };
  if (sameDays(moved.days, WEEKDAYS)) return { kind: "weekdays", time };
  return { kind: "weekly", days: moved.days, time };
}

/** What the runtime is sent for a repeat picked in the viewer's zone. */
export function scheduleFor(
  repeat: Repeat,
  runtime: "hermes" | "openclaw",
  zone: string,
  now = new Date(),
): { schedule: string; timezone?: string } {
  if (repeat.kind === "minutes") return { schedule: `every ${repeat.every}m` };
  if (repeat.kind === "hours") return { schedule: `every ${repeat.every}h` };
  const days = repeat.kind === "daily" ? null : repeat.kind === "weekdays" ? WEEKDAYS : repeat.days;
  const cron = (minuteOfDay: number, cronDays: number[] | null) =>
    `${minuteOfDay % 60} ${Math.floor(minuteOfDay / 60)} * * ${cronDays ? cronDays.join(",") : "*"}`;
  if (runtime === "openclaw") return { schedule: cron(fromTime(repeat.time), days), timezone: zone };
  const moved = moveZone(fromTime(repeat.time), days, zone, AGENT_CLOCK_ZONE, now);
  return { schedule: cron(moved.minuteOfDay, moved.days) };
}

export function formatTime(time: string): string {
  return new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit", timeZone: "UTC" }).format(
    new Date(Date.UTC(1970, 0, 1, ...(time.split(":").map(Number) as [number, number]))),
  );
}

function joinNames(names: string[]): string {
  return names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

/** A repeat in words, such as "Weekdays at 9:00 AM". */
export function describeRepeat(repeat: Repeat): string {
  switch (repeat.kind) {
    case "minutes":
      return repeat.every === 1 ? "Every minute" : `Every ${repeat.every} minutes`;
    case "hours":
      return repeat.every === 1 ? "Every hour" : `Every ${repeat.every} hours`;
    case "daily":
      return `Every day at ${formatTime(repeat.time)}`;
    case "weekdays":
      return `Weekdays at ${formatTime(repeat.time)}`;
    case "weekly":
      return `Every ${joinNames(repeat.days.map((day) => DAY_NAMES[day]))} at ${formatTime(repeat.time)}`;
  }
}

/** A listed schedule in words in the viewer's zone, or as listed when it is not one the picker makes. */
export function describeSchedule(text: string, zone: string, now = new Date()): string {
  const repeat = readSchedule(text, zone, now);
  return repeat ? describeRepeat(repeat) : text;
}

/** The time of a day-based repeat on the Agent's clock, when the runtime keeps no zone of its own. */
export function agentClockTime(repeat: Repeat, zone: string, now = new Date()): string | null {
  if (repeat.kind === "minutes" || repeat.kind === "hours") return null;
  return toTime(moveZone(fromTime(repeat.time), null, zone, AGENT_CLOCK_ZONE, now).minuteOfDay);
}

export const DAY_ORDER = [1, 2, 3, 4, 5, 6, 0];
export const SHORT_DAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
export const FULL_DAY = DAY_NAMES;
