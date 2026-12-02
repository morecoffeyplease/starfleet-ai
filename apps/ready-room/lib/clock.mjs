export function systemClock() {
  return new Date();
}

export function clockDate(now = systemClock) {
  const value = typeof now === "function" ? now() : now;
  const date = value instanceof Date ? new Date(value.getTime()) : new Date(value);
  if (!Number.isFinite(date.getTime())) throw new Error("The configured clock returned an invalid date.");
  return date;
}

export function clockTimestamp(now = systemClock) {
  return clockDate(now).toISOString();
}

export function dateInTimeZone(now = systemClock, timeZone) {
  const date = clockDate(now);
  let formatter;
  try {
    formatter = new Intl.DateTimeFormat("en-US", {
      ...(timeZone ? { timeZone } : {}),
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    });
  } catch {
    throw new Error("The configured project time zone is invalid.");
  }
  const values = Object.fromEntries(formatter.formatToParts(date).map(({ type, value }) => [type, value]));
  return `${values.year}-${values.month}-${values.day}`;
}
