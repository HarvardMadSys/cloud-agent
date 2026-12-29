import type { CSSProperties, ReactNode } from 'react';

import {
  DIAL_SIZE,
  RADIUS,
  RING_WIDTH,
  ringPath,
  segmentPaths,
  turnSegments,
} from './dialGeometry';
import styles from './serverDials.module.css';
import { HIGH_SHARE, type LoadCell, type ServerLoad } from './serverLoad';

/** What one ring of the dial measures. */
export type DialPart = 'turns' | 'cpu' | 'memory';

/** The width of the band around a ring that answers the pointer, up to the next ring's. */
const REACH = 14;

export const isHigh = (cell: LoadCell) => cell.share !== null && cell.share >= HIGH_SHARE;

function Ring({
  part,
  shown,
  children,
}: {
  part: DialPart;
  shown: DialPart | null;
  children: ReactNode;
}) {
  return (
    <g className={styles.ring} data-back={shown !== null && shown !== part}>
      {children}
      <path
        data-part={part}
        d={ringPath(RADIUS[part])}
        fill="none"
        stroke="transparent"
        strokeWidth={REACH}
        pointerEvents="stroke"
      />
    </g>
  );
}

/** A share of a ring, from the top. The path counts as 1 long, so a share is its own dash. */
function Arc({ radius, share, look }: { radius: number; share: number; look: string }) {
  if (share <= 0) return null;
  return (
    <path
      d={ringPath(radius)}
      pathLength={1}
      strokeDasharray={`${Math.min(share, 1)} 2`}
      className={`${styles.mark} ${styles.arc} ${look}`}
    />
  );
}

function Turns({ slots, closed }: { slots: ServerLoad['slots']; closed: boolean }) {
  const { running, limit } = slots;
  const segments = turnSegments(running, limit);
  if (segments === null) {
    return (
      <>
        <path d={ringPath(RADIUS.turns)} className={styles.track} data-closed={closed} />
        {limit !== null && limit > 0 && (
          <Arc
            radius={RADIUS.turns}
            share={running / limit}
            look={running > limit ? styles.high : styles.turns}
          />
        )}
      </>
    );
  }
  const paths = segmentPaths(segments.length);
  return segments.map((state, index) =>
    state === 'free' ? (
      <path key={index} d={paths[index]} className={styles.track} data-closed={closed} />
    ) : (
      <path
        key={index}
        d={paths[index]}
        className={`${styles.mark} ${styles.segment} ${state === 'over' ? styles.high : styles.turns}`}
        style={{ '--dial-at': index / segments.length } as CSSProperties}
      />
    ),
  );
}

function LoadRing({ part, cell }: { part: 'cpu' | 'memory'; cell: LoadCell | undefined }) {
  return (
    <>
      <path d={ringPath(RADIUS[part])} className={styles.track} />
      {cell && (
        <Arc
          radius={RADIUS[part]}
          share={cell.share ?? 0}
          look={isHigh(cell) ? styles.high : styles[part]}
        />
      )}
    </>
  );
}

/** What the middle of the dial says: the ring pointed at, or the turns. */
function middle(load: ServerLoad, shown: DialPart | null): { figure: string; unit: string } {
  if (shown === 'cpu' || shown === 'memory') {
    const { share, text } = load[shown];
    return { figure: share === null ? '–' : text, unit: shown === 'cpu' ? 'CPU' : 'Memory' };
  }
  const { running, limit } = load.slots;
  return { figure: String(running), unit: limit === null ? 'running' : `of ${limit}` };
}

function Middle({ load, shown }: { load: ServerLoad | null; shown: DialPart | null }) {
  const center = load && middle(load, shown);
  return (
    <span className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
      {center ? (
        <>
          <span
            className={`text-2xl font-semibold leading-7 tracking-[-0.02em] tabular-nums ${load.stale ? 'text-muted' : 'text-foreground'}`}
          >
            {center.figure}
          </span>
          <span className="text-xs leading-4 text-muted">{center.unit}</span>
        </>
      ) : (
        <span className="text-xl leading-7 text-muted">–</span>
      )}
    </span>
  );
}

/**
 * A server as a dial: around it a segment for each turn it runs at once, lit where one runs, then
 * how much of its CPU and of its memory is in use. It draws what is written beside it, so it is
 * hidden from a screen reader.
 */
export function ServerDial({
  load,
  closed = false,
  making = false,
  shown = null,
  small = false,
  className = '',
}: {
  /** Null while no host of the server reports. */
  load: ServerLoad | null;
  /** It takes no new work, so its free places are not on offer. */
  closed?: boolean;
  /** It is being created. */
  making?: boolean;
  /** The ring that stands out. */
  shown?: DialPart | null;
  /** Without the figure in the middle, for a dial beside a line of text. */
  small?: boolean;
  className?: string;
}) {
  return (
    <div aria-hidden="true" className={`relative aspect-square shrink-0 ${className}`}>
      <svg
        viewBox={`0 0 ${DIAL_SIZE} ${DIAL_SIZE}`}
        strokeWidth={RING_WIDTH}
        className={`block h-full w-full ${load?.stale ? styles.stale : ''}`}
      >
        <Ring part="turns" shown={shown}>
          {load ? (
            <Turns slots={load.slots} closed={closed} />
          ) : (
            <path d={ringPath(RADIUS.turns)} className={styles.track} data-closed="true" />
          )}
          {making && (
            <g className={styles.making}>
              <Arc radius={RADIUS.turns} share={0.16} look={styles.turns} />
            </g>
          )}
        </Ring>
        <Ring part="cpu" shown={shown}>
          <LoadRing part="cpu" cell={load?.cpu} />
        </Ring>
        <Ring part="memory" shown={shown}>
          <LoadRing part="memory" cell={load?.memory} />
        </Ring>
      </svg>
      {!small && <Middle load={load} shown={shown} />}
    </div>
  );
}
