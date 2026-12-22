'use client';

// What an admin page draws where something is still being read: its outline, in the geometry of
// what comes, so nothing on the page moves when it arrives. `useSkeleton` says when it is drawn;
// until then it holds the place unseen.

import { useEffect, useState, type ReactNode } from 'react';

import { useSkeleton } from '@/lib/useSkeleton';
import { DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';

/** One grey bar. `className` gives its size: `h-3 w-24`. */
export function Bone({ className }: { className: string }) {
  return (
    <span className={`block rounded bg-surface-hover motion-safe:animate-pulse ${className}`} />
  );
}

/**
 * An outline over the block that took its place. It fades from the moment the block is there and
 * goes with its fade: `useSkeleton` would hold it first, over rows that are ready to use.
 */
function FadingOutline({ name, children }: { name: string; children: ReactNode }) {
  const [faded, setFaded] = useState(false);
  if (faded) return null;
  return (
    <div
      aria-hidden="true"
      data-outline={name}
      onAnimationEnd={({ target, currentTarget }) => {
        if (target === currentTarget) setFaded(true);
      }}
      className="ui-skeleton-out pointer-events-none absolute inset-0 z-20 overflow-hidden bg-surface"
    >
      {children}
    </div>
  );
}

/**
 * A block that is read before it is drawn, and its outline until then. Put what stands under a
 * block of unknown height in `children` too, so it is drawn once its place is known. A screen
 * reader hears `label` at once.
 */
export function Outlined({
  name,
  loading,
  label,
  outline,
  mounted = false,
  className = '',
  children,
}: {
  /** The page and block, for `useSkeleton`. */
  name: string;
  loading: boolean;
  label: string;
  outline: ReactNode;
  /** Mount `children` while loading, unseen: for blocks that keep what they read themselves. */
  mounted?: boolean;
  /** How `children` are laid out. */
  className?: string;
  children: ReactNode;
}) {
  const { phase, carried } = useSkeleton(loading, name);
  const entrance = phase === 'waiting' ? 'invisible' : carried ? '' : 'ui-enter';
  return (
    <div className="relative min-w-0">
      {loading && (
        <p role="status" className="sr-only">
          {label}
        </p>
      )}
      {/* Without a height: a page that could scroll with nothing to focus would take the focus from
          the link that opened it. */}
      {(mounted || !loading) && (
        <div className={`${className} ${loading ? 'invisible h-0 overflow-hidden' : ''}`}>
          {children}
        </div>
      )}
      {loading && (
        <div aria-hidden="true" data-outline={name} className={`overflow-hidden ${entrance}`}>
          {outline}
        </div>
      )}
      {!loading && phase !== 'gone' && <FadingOutline name={name}>{outline}</FadingOutline>}
    </div>
  );
}

/** How long one slow read may keep what is under it unseen. */
const WAIT_LIMIT_MS = 3_000;

/**
 * Whether to draw something whose place depends on a read above it. It waits for `ready`, so it is
 * drawn where it stays, but no longer than `WAIT_LIMIT_MS`: a read that hangs must not hide what
 * the others answered. Once drawn, it stays drawn.
 */
export function useDrawn(ready: boolean): boolean {
  const [drawn, setDrawn] = useState(ready);
  if (ready && !drawn) setDrawn(true);
  useEffect(() => {
    if (drawn) return undefined;
    const timer = setTimeout(() => setDrawn(true), WAIT_LIMIT_MS);
    return () => clearTimeout(timer);
  }, [drawn]);
  return ready || drawn;
}

/** A block under one whose height is known only once it is read: unseen until `ready`. */
export function Below({
  ready,
  className = '',
  children,
}: {
  ready: boolean;
  className?: string;
  children: ReactNode;
}) {
  const drawn = useDrawn(ready);
  return <div className={`${className} ${drawn ? '' : 'invisible'}`}>{children}</div>;
}

export interface OutlineColumn {
  label?: ReactNode;
  /** The width of what its cells hold, as a class. */
  bone: string;
  /** Lines in a cell; one unless given. */
  lines?: number;
  /** Right-aligned, as a column of numbers is. */
  end?: boolean;
}

/**
 * The outline of a table drawn with `DATA_TABLE`: its own headings over a few rows as tall as
 * `row` says. A short table is the common case, so `rows` stays small unless the count is known.
 */
export function TableOutline({
  columns,
  rows,
  row,
  className = '',
}: {
  columns: OutlineColumn[];
  rows: number;
  /** The height of a row, as a class. */
  row: string;
  /** The table's minimum width, as a class. */
  className?: string;
}) {
  return (
    <table className={`${DATA_TABLE} ${className}`}>
      <thead>
        <tr>
          {columns.map(({ label, end }, index) => (
            <th key={index} className={`${DATA_TH} ${end ? 'text-right' : ''}`}>
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {Array.from({ length: rows }, (_, index) => (
          <tr key={index} className={`${row} [&:last-child>*]:border-b-0`}>
            {columns.map(({ bone, lines = 1, end }, column) => (
              <td key={column} className={`${DATA_TD} !py-0`}>
                {Array.from({ length: lines }, (_line, line) => (
                  <Bone
                    key={line}
                    className={`my-1.5 h-2.5 ${bone} ${end ? 'ml-auto' : ''} ${line > 0 ? 'opacity-60' : ''}`}
                  />
                ))}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The outline of a list of facts or settings: a label and a value to a row. */
export function RowsOutline({ rows, row = 'h-10' }: { rows: number; row?: string }) {
  return (
    <div>
      {Array.from({ length: rows }, (_, index) => (
        <div
          key={index}
          className={`flex items-center justify-between gap-6 border-b border-border/60 last:border-b-0 ${row}`}
        >
          <Bone className="h-2.5 w-2/5" />
          <Bone className="h-2.5 w-1/5" />
        </div>
      ))}
    </div>
  );
}

/** The outline of a headed block of such rows. */
export function GroupOutline({ rows, row }: { rows: number; row?: string }) {
  return (
    <div className="min-w-0">
      <div className="border-b border-border pb-2">
        <Bone className="my-1.5 h-3 w-32" />
      </div>
      <div className="pt-3">
        <RowsOutline rows={rows} row={row} />
      </div>
    </div>
  );
}
