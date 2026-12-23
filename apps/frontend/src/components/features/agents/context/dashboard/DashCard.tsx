'use client';

import type { ReactNode } from 'react';
import { CardInfo, type CardNote } from '../CardInfo';

/** One dashboard section, set apart by the space around it. */
export function DashCard({
  title,
  notes,
  aside,
  children,
}: {
  title: string;
  /** The card's longer notes, behind its (i). */
  notes?: CardNote[];
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section data-context-section="" className="min-w-0 border-t border-border pt-4">
      <div className="mb-3 flex min-h-7 flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <div className="flex items-center gap-1">
          <h3 className="text-[15px] font-semibold tracking-[-0.01em] text-foreground">{title}</h3>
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
