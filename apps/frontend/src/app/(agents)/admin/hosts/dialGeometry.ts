// Where the marks of a server's dial are drawn (`ServerDial`): a ring with a segment for each turn
// the server runs at once, around an arc for CPU and one for memory. Every ring starts at the top
// and runs clockwise. SVG units; the dial is `DIAL_SIZE` square.

export const DIAL_SIZE = 160;
export const RING_WIDTH = 9;
export const RADIUS = { turns: 73, cpu: 58, memory: 45 };

/** Over this many turns the segments would run together, and the ring is drawn whole. */
export const MOST_SEGMENTS = 36;

/** Between two segments, from round end to round end. */
const SEGMENT_GAP = 4;

const CENTER = DIAL_SIZE / 2;

function pointAt(radius: number, angle: number): string {
  const x = CENTER + radius * Math.sin(angle);
  const y = CENTER - radius * Math.cos(angle);
  return `${x.toFixed(2)} ${y.toFixed(2)}`;
}

/** A clockwise path between two angles, in radians from the top. */
function arcPath(radius: number, from: number, to: number): string {
  const long = to - from > Math.PI ? 1 : 0;
  return `M ${pointAt(radius, from)} A ${radius} ${radius} 0 ${long} 1 ${pointAt(radius, to)}`;
}

/** The whole ring, from the top. In two halves, since an arc cannot end where it starts. */
export function ringPath(radius: number): string {
  const back = `A ${radius} ${radius} 0 0 1 ${pointAt(radius, 0)}`;
  return `${arcPath(radius, 0, Math.PI)} ${back}`;
}

/**
 * One path for each of `count` equal segments of the outer ring. Their round ends reach half a
 * width past the path, so each path is that much shorter at both ends. The first gap is centred on
 * the top.
 */
export function segmentPaths(count: number): string[] {
  const radius = RADIUS.turns;
  if (count === 1) return [ringPath(radius)];
  const step = (2 * Math.PI) / count;
  const inset = (SEGMENT_GAP + RING_WIDTH) / 2 / radius;
  // A segment too short for two round ends is a dot.
  const start = Math.min(inset, step / 2 - 0.001);
  return Array.from({ length: count }, (_, index) =>
    arcPath(radius, index * step + start, (index + 1) * step - start),
  );
}

/** What each segment of the outer ring says. */
export type SegmentState =
  /** A turn runs in it. */
  | 'running'
  /** A turn that runs over a limit that has come down since. */
  | 'over'
  | 'free';

/** A segment for each place of a server, or null for a ring that is drawn whole. */
export function turnSegments(running: number, limit: number | null): SegmentState[] | null {
  if (limit === null) return null;
  const count = Math.max(running, limit);
  if (count === 0 || count > MOST_SEGMENTS) return null;
  return Array.from({ length: count }, (_, index) =>
    index >= running ? 'free' : index >= limit ? 'over' : 'running',
  );
}
