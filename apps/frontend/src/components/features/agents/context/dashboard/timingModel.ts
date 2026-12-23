// The Timing Stats strip's geometry. Adapted from bowenliang123/dsh-context
// `src/client/components/timingStrip.tsx` (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001). Gaps between executions are not drawn, and past
// `TIMING_DOM_MAX` bands the strip is one CSS gradient.

import type { ThreadTimingApi, TimingKind } from '@/lib/api/agents';

export const TIMING_DOM_MAX = 600;

interface StripBand {
  kind: TimingKind;
  leftPct: number;
  widthPct: number;
  start: number;
  ms: number;
}

export function stripBands(segments: ThreadTimingApi['segments']): {
  bands: StripBand[];
  total: number;
} {
  const valid = segments.filter(
    (s) => Number.isFinite(s.start_ms) && Number.isFinite(s.end_ms) && s.end_ms > s.start_ms,
  );
  const total = valid.reduce((sum, s) => sum + s.end_ms - s.start_ms, 0);
  if (total <= 0) return { bands: [], total: 0 };
  let cursor = 0;
  const bands = valid.map((s) => {
    const ms = s.end_ms - s.start_ms;
    const band = {
      kind: s.kind,
      leftPct: (cursor / total) * 100,
      widthPct: (ms / total) * 100,
      start: s.start_ms,
      ms,
    };
    cursor += ms;
    return band;
  });
  return { bands, total };
}

/** The band under `pct` (0–100), by binary search over sorted bands. */
export function bandAt(bands: readonly { leftPct: number }[], pct: number): number {
  let lo = 0;
  let hi = bands.length - 1;
  let hit = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    if (bands[mid].leftPct <= pct) {
      hit = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return hit;
}

/** The palette's light steps for the gradient: Tailwind classes cannot be interpolated into one. */
const TIMING_CSS: Record<TimingKind, string> = {
  reasoning: 'rgb(147 51 234)',
  text: 'rgb(232 121 249)',
  toolarg: 'rgb(14 165 233)',
  tools: 'rgb(37 99 235)',
  unsplit: 'rgb(100 116 139)',
};

export function stripGradient(bands: readonly StripBand[], only: TimingKind | null): string {
  const runs: { color: string; start: number; end: number }[] = [];
  for (const band of bands) {
    const color = only === null || band.kind === only ? TIMING_CSS[band.kind] : 'transparent';
    const end = band.leftPct + band.widthPct;
    const last = runs.at(-1);
    if (last && last.color === color) last.end = end;
    else runs.push({ color, start: band.leftPct, end });
  }
  return `linear-gradient(to right, ${runs
    .map((r) => `${r.color} ${r.start.toFixed(4)}% ${r.end.toFixed(4)}%`)
    .join(', ')})`;
}

export const TIMING_ORDER: TimingKind[] = ['reasoning', 'text', 'toolarg', 'tools', 'unsplit'];
