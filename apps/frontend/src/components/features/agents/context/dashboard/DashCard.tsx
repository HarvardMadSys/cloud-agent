'use client';

import type { ReactNode } from 'react';
import { TERM_CLASS } from '@/components/ui/Term';
import { CardInfo, type CardNote } from '../CardInfo';

/**
 * One dashboard section: a title over a hairline, with an optional control on
 * the right. It has no frame of its own: the space around it sets it apart.
 */
export function DashCard({
  title,
  notes = [],
  aside,
  children,
  className = '',
}: {
  title: string;
  /** The card's longer notes, behind its (i). */
  notes?: CardNote[];
  aside?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`min-w-0 border-t border-border pt-4 ${className}`}>
      <div className="mb-3 flex min-h-7 flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <div className="flex items-center gap-1">
          <h3 className="text-[15px] font-semibold tracking-[-0.01em] text-foreground">{title}</h3>
          <CardInfo card={title} notes={notes} />
        </div>
        {aside}
      </div>
      {children}
    </section>
  );
}

/** A two-or-more way switch in the dashboard's cards (Step/Turn, Total/Delta…). */
export function Toggle<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: { value: T; label: string; disabled?: boolean; tip?: string }[];
  onChange: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex gap-3 text-[13px]">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={value === option.value}
          disabled={option.disabled}
          title={option.tip}
          onClick={() => onChange(option.value)}
          className={`ui-focus-ring rounded py-0.5 transition-colors duration-[var(--ui-duration-fast)] [@media(pointer:coarse)]:min-h-11 ${
            value === option.value
              ? 'font-medium text-foreground'
              : 'text-muted hover:text-foreground'
          } disabled:cursor-not-allowed disabled:opacity-50`}
        >
          {/* An option that explains itself on hover says so with the dotted underline. */}
          {option.tip ? <span className={TERM_CLASS}>{option.label}</span> : option.label}
        </button>
      ))}
    </div>
  );
}

/** A share as words: never "0%" for a positive value. */
export function shareText(value: number, total: number): string {
  if (total <= 0 || value <= 0) return '0%';
  const pct = (value / total) * 100;
  if (pct < 1) return '<1%';
  return `${Math.round(pct)}%`;
}
