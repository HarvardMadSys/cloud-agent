'use client';

import { useId, type ReactNode, type Ref } from 'react';
import { CardInfo, type CardNote } from '../CardInfo';

/** The line under a card's title, one height in every card so that a pair lines up below it. */
export const TOOLBAR = 'flex min-h-9 flex-wrap items-center justify-between gap-x-3 gap-y-1';

/** One dashboard section, set apart by a hairline and the space around it. */
export function DashCard({
  title,
  notes,
  aside,
  first = false,
  region = false,
  titleRef,
  children,
}: {
  title: string;
  /** The card's longer notes, behind its (i). */
  notes?: CardNote[];
  aside?: ReactNode;
  /** The page's first section: nothing above it to be set apart from. */
  first?: boolean;
  /** A landmark of its own, by its title. */
  region?: boolean;
  /** For a card that takes the focus when a button of its own goes away. */
  titleRef?: Ref<HTMLHeadingElement>;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section
      data-context-section=""
      aria-labelledby={region ? id : undefined}
      className={`min-w-0 ${first ? '' : 'border-t border-border pt-4'}`}
    >
      <div className="mb-3 flex min-h-7 flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <div className="flex items-center gap-1">
          <h3
            ref={titleRef}
            id={id}
            tabIndex={titleRef ? -1 : undefined}
            className="ui-focus-ring rounded-sm text-[15px] font-semibold tracking-[-0.01em] text-foreground"
          >
            {title}
          </h3>
          <CardInfo card={title} notes={notes ?? []} />
        </div>
        {aside}
      </div>
      {children}
    </section>
  );
}

/** A share as words: never "0%" for a positive value. */
export function shareText(value: number, total: number): string {
  if (total <= 0 || value <= 0) return '0%';
  const pct = (value / total) * 100;
  if (pct < 1) return '<1%';
  return `${Math.round(pct)}%`;
}
