export function contextHref(jobId: string): string {
  return `/${encodeURIComponent(jobId)}?view=context`;
}

export function opensContext(search: string): boolean {
  return new URLSearchParams(search).get('view') === 'context';
}

function fraction(value: number | null, scale: number): number | null {
  if (value === null || !(scale > 0) || !Number.isFinite(value)) return null;
  return Math.min(1, Math.max(0, value / scale));
}

/**
 * A conversation's bar in the insights list, against its window when one was reported and otherwise
 * against the widest conversation shown, so that a missing window is never drawn as a full one.
 */
export function contextBar(
  peak: number | null,
  latest: number | null,
  window: number | null,
  widest: number,
): { peak: number; latest: number | null } {
  const scale = window !== null && window > 0 ? Math.max(window, peak ?? 0) : widest;
  return { peak: fraction(peak, scale) ?? 0, latest: fraction(latest, scale) };
}

/** `+12.3K`, `−4.1K`, `0`: a signed change in compact tokens. */
export function signedTokens(delta: number | null, compact: (value: number) => string): string {
  if (delta === null || !Number.isFinite(delta)) return '—';
  if (delta === 0) return '0';
  return `${delta > 0 ? '+' : '−'}${compact(Math.abs(delta))}`;
}
