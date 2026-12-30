// One formatter per kind of number, so that one value reads the same in Chat, Trajectory and
// Context. A missing value is never formatted as a number.

/**
 * Rounds a time the way the reader will see it, so that callers branch on the printed value: the
 * gap between the two is how "60.0s" happens. The decimal is kept below 100 only.
 */
export function rounded(value: number): number {
  return value >= 100 ? Math.round(value) : Math.round(value * 10) / 10;
}

export function trim(value: number): string {
  const shown = rounded(value);
  return Number.isInteger(shown) ? String(shown) : shown.toFixed(1);
}

const SPANS = [
  [86_400, 'd'],
  [3_600, 'h'],
  [60, 'm'],
  [1, 's'],
] as const;

/** A length in `most` units from the largest it reaches, without those that are zero. */
function inUnits(ms: number | null | undefined, most: number): string | null {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms < 0) return null;
  if (Math.round(ms) < 1000) return `${Math.round(ms)}ms`;
  const seconds = rounded(ms / 1000);
  if (seconds < 60) return `${trim(seconds)}s`;
  let rest = Math.round(seconds);
  const first = SPANS.findIndex(([size]) => rest >= size);
  const parts: string[] = [];
  for (const [size, unit] of SPANS.slice(first, first + most)) {
    const count = Math.floor(rest / size);
    if (count) parts.push(`${count}${unit}`);
    rest %= size;
  }
  return parts.join(' ');
}

/**
 * 420ms, 4.2s, 42s, 2m 5s, 1h 48m, 2d 3h. The seconds of an hour or more are cut, as a clock cuts
 * them; `durationTip` keeps them for the reader.
 */
export function formatDuration(ms: number | null | undefined): string | null {
  return inUnits(ms, 2);
}

/** The same to the second at any length: 1h 48m 10s, 2d 3h 4m 5s. */
export function wholeDuration(ms: number | null | undefined): string | null {
  return inUnits(ms, SPANS.length);
}

/**
 * A clock that runs: `formatDuration`, or `wholeDuration`, of the whole seconds that have passed.
 * It keeps the zero of "3m 0s", so that its width holds as they tick.
 */
export function runClock(ms: number, say = formatDuration): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds === 0) return '0s';
  const length = say(seconds * 1000)!;
  const ticks = seconds < 3600 || say === wholeDuration;
  return ticks && seconds % 60 === 0 ? `${length} 0s` : length;
}

/** What the tip over a length says: the whole of one that `formatDuration` cut, and `words`. */
export function durationTip(
  ms: number | null | undefined,
  words?: string | null,
): string | undefined {
  const whole = wholeDuration(ms);
  const cut = whole !== formatDuration(ms);
  return [cut && whole, words].filter(Boolean).join('\n') || undefined;
}

/** A measured value: a finite number, zero or more. Anything else was not measured, and is null. */
export function finiteMetric(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

const toTenth = (value: number) => Math.round(value * 10) / 10;

/**
 * A size in the largest unit it reaches, chosen by the rounded value: never "1024 KB". It has one
 * decimal at every size, unless that is a zero.
 */
function scaled(bytes: number, units: readonly string[], gap: string): string {
  let value = bytes;
  let unit = 0;
  while (toTenth(value) >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${toTenth(value)}${gap}${units[unit]}`;
}

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB'];
const BINARY_UNITS = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];

const measured = (bytes: number | null | undefined): bytes is number =>
  typeof bytes === 'number' && Number.isFinite(bytes) && bytes >= 0;

/** 1.2GB, as tight as the durations it stands among. */
export function formatBytes(bytes: number | null | undefined): string | null {
  return measured(bytes) ? scaled(bytes, UNITS, '') : null;
}

/** 1.8 MB, for the size of a file. */
export function formatFileSize(bytes: number): string {
  return scaled(bytes, UNITS, ' ');
}

/** 1.2 GiB: Admin names the binary unit, which is what the sandbox and the host report in. */
export function formatBinaryBytes(bytes: number | null | undefined): string | null {
  return measured(bytes) ? scaled(bytes, BINARY_UNITS, ' ') : null;
}

/** CPU time, which the kernel counts in microseconds, as a length. */
export function cpuMs(usec: number | null | undefined): number | null {
  const measured = finiteMetric(usec);
  return measured === null ? null : measured / 1000;
}

const STANDARD = new Intl.NumberFormat('en-US');
/** Three digits and one decimal at least, but for zeros at the end. */
const COMPACT = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumSignificantDigits: 3,
  maximumFractionDigits: 1,
  roundingPriority: 'morePrecision',
});

/** 9,907 stays whole; 1,234,567 reads 1.23M, 397,212,004 reads 397.2M. A dash for none reported. */
export function compactCount(value: number | null | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return '—';
  return value < 10_000 ? STANDARD.format(value) : COMPACT.format(value);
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
    const shown = toTenth(value / scale);
    if (shown < 1000 || suffix === 'B') return `${shown}${suffix}`;
  }
  return '—';
}
