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
          // One quiet line, set on the column's edge: the answer under it is
          // what the turn is for.
          className="ui-focus-ring my-1 inline-flex min-h-7 items-center gap-1.5 rounded-md text-[13px] text-secondary transition-colors hover:text-foreground [@media(pointer:coarse)]:min-h-11"
        >
          <Chevron
            className={`transition-transform duration-snappy ease-spring-snappy motion-reduce:transition-none ${expanded ? 'rotate-90' : ''}`}
          />
          {t(expanded ? 'transcript.hideProcess' : 'transcript.showProcess', { count })}
        </button>
      ) : null}
      <div
        id={bodyId}
        hidden={collapsed}
        aria-label={t('transcript.process')}
        // Only a press opens a folded section, so what it shows fades in. No
        // more than a fade: the reading position is found from its rows' tops.
        className={enabled && expanded ? 'ui-enter' : undefined}
      >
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
