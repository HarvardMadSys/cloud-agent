'use client';

import { useState, type ReactNode } from 'react';
import { useSkeleton } from '@/lib/useSkeleton';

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
