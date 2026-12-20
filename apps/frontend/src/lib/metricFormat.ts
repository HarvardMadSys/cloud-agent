// How the conversation's numbers are written, wherever they appear: Chat (the
// totals under the composer, a turn's footer and usage line), Trajectory and
// Context. One formatter per kind of number, so one value never reads "523.3k"
// in one place, "523k" in another and "523.3K" in a third.
//
// A missing value is never formatted as a number: the token formatters answer
// a dash, the duration and size formatters null, so each caller decides how it
// says that nothing was measured.

/**
 * Round the way the reader will see it, so callers can branch on the printed
 * value rather than the one before rounding — the gap between the two is how
 * "60.0s" and "1024MB" happen.
 *
 * The decimal is kept below 100 because that is where it still carries
 * meaning — "18.2s" of CPU is a different statement from "18s" — and dropped
 * above it, where a tenth of a gigabyte is noise in a footer.
 */
export function rounded(value: number): number {
  return value >= 100 ? Math.round(value) : Math.round(value * 10) / 10;
}

/** The rounded value as printed: one decimal at most, and no trailing ".0". */
export function trim(value: number): string {
  const shown = rounded(value);
  return Number.isInteger(shown) ? String(shown) : shown.toFixed(1);
}

/** Durations: 420ms, 4.2s, 42s, 2m 5s. */
export function formatDuration(ms: number | null | undefined): string | null {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return null;
  if (ms < 1000) return `${Math.round(ms)}ms`;
  // Rounding is decided once, before the branch: 59.96s rounds to 60, and a
  // branch taken on the unrounded value renders it as "60.0s" — or, one
  // minute later, as "1m 60s".
  const seconds = rounded(ms / 1000);
  if (seconds < 60) return `${trim(seconds)}s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds - minutes * 60);
  return rest ? `${minutes}m ${rest}s` : `${minutes}m`;
}

export function formatBytes(bytes: number | null | undefined): string | null {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return null;
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  // Compared after rounding, so a value that will *print* as 1024 climbs to
  // the next unit instead of rendering as "1024MB".
  while (rounded(value) >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${trim(value)}${units[unit]}`;
}

/** CPU time, reported in the same unit a person would say it in. */
export function formatCpu(usec: number | null | undefined): string | null {
  if (typeof usec !== 'number' || !Number.isFinite(usec) || usec < 0) return null;
  return formatDuration(usec / 1000);
}

const TOKEN_UNITS: ReadonlyArray<readonly [number, string]> = [
  [1e3, 'k'],
  [1e6, 'M'],
  [1e9, 'B'],
];

/**
 * A token count, short: 812, 9.9k, 523.3k, 5.8M.
 *
 * Lowercase k, uppercase M and B, and at most one decimal at every size, with
 * a trailing ".0" left off. The unit is chosen after rounding, so 999,950
 * reads 1M rather than 1000k. A dash for a count nobody reported.
 */
export function formatTokens(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '—';
  if (Math.round(value) < 1000) return String(Math.round(value));
  for (const [scale, suffix] of TOKEN_UNITS) {
    const scaled = Math.round((value / scale) * 10) / 10;
    if (scaled < 1000 || suffix === 'B') {
      return `${Number.isInteger(scaled) ? scaled : scaled.toFixed(1)}${suffix}`;
    }
  }
  return String(Math.round(value));
}

/** A token count estimated from characters, never reported: "≈59.4k". */
export function formatTokenEstimate(value: number | null | undefined): string {
  const shown = formatTokens(value);
  return shown === '—' ? shown : `≈${shown}`;
}
