'use client';

// A section of a transcript's process rows: reasoning, calls and milestones
// next to each other in one attempt. Compact folds a completed turn's sections
// behind one toggle that counts what they hold.

import { memo, useEffect, useId, useRef, useState, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { Chevron } from './activityIcons';
import { drawsSame } from './drawsSame';
import { ProcessDisclosureState, type DisclosureState } from './transcriptDisclosure';

function ProcessDisclosure({
  enabled,
  count,
  children,
}: {
  enabled: boolean;
  count: number;
  children: ReactNode;
}) {
  const t = useT();
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    setExpanded(false);
  }, [enabled]);
  const bodyId = useId();
  const states = useRef(new Map<string, DisclosureState>());
  const collapsed = enabled && !expanded;
  return (
    <section data-transcript-process data-transcript-process-collapsed={collapsed || undefined}>
      {enabled ? (
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => setExpanded((value) => !value)}
          className="my-2 inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 focus-visible:outline-crimson dark:text-gray-400 dark:hover:bg-white/5"
        >
          <Chevron className={expanded ? 'rotate-90' : ''} />
          {t(expanded ? 'transcript.hideProcess' : 'transcript.showProcess', { count })}
        </button>
      ) : null}
      <div id={bodyId} hidden={collapsed} aria-label={t('transcript.process')}>
        <ProcessDisclosureState.Provider value={states.current}>
          {collapsed ? null : children}
        </ProcessDisclosureState.Provider>
      </div>
    </section>
  );
}

// A section whose rows draw as they did is left as it was: a streamed event
// changes the newest rows, not the sections before them.
export const ProcessSection = memo(
  ProcessDisclosure,
  (previous, next) =>
    previous.enabled === next.enabled &&
    previous.count === next.count &&
    drawsSame(previous.children, next.children),
);
