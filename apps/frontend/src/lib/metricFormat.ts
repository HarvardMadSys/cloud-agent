// One formatter per kind of number, so that one value reads the same in Chat, Trajectory and
// Context. A missing value is never formatted as a number.

/**
 * Rounds the way the reader will see it, so that callers branch on the printed value: the gap
 * between the two is how "60.0s" and "1024MB" happen. The decimal is kept below 100 only.
 */
export function rounded(value: number): number {
  return value >= 100 ? Math.round(value) : Math.round(value * 10) / 10;
}

export function trim(value: number): string {
  const shown = rounded(value);
  return Number.isInteger(shown) ? String(shown) : shown.toFixed(1);
}

/** 420ms, 4.2s, 42s, 2m 5s. */
export function formatDuration(ms: number | null | undefined): string | null {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return null;
  if (Math.round(ms) < 1000) return `${Math.round(ms)}ms`;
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
  while (rounded(value) >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${trim(value)}${units[unit]}`;
}

export function formatCpu(usec: number | null | undefined): string | null {
  if (typeof usec !== 'number' || !Number.isFinite(usec) || usec < 0) return null;
  return formatDuration(usec / 1000);
}

const TOKEN_UNITS: ReadonlyArray<readonly [number, string]> = [
  [1e3, 'K'],
  [1e6, 'M'],
  [1e9, 'B'],
];

/** 812, 9.9K, 523.3K, 5.8M; a dash for a count nobody reported. */
export function formatTokens(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '—';
  if (Math.round(value) < 1000) return String(Math.round(value));
  for (const [scale, suffix] of TOKEN_UNITS) {
    const scaled = Math.round((value / scale) * 10) / 10;
    if (scaled < 1000 || suffix === 'B') return `${scaled}${suffix}`;
  }
  return '—';
}
