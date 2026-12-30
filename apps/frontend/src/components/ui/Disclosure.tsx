'use client';

import type { ReactNode } from 'react';
import { Disclosing, glideHolder } from './Disclosing';
import { DISCLOSURE_SUMMARY, DisclosureChevron } from './DisclosureChevron';

/** A line of words that opens something under it. */
const LINE = 'w-fit rounded';
/** The whole width of a bordered box or of a group's row. */
const ROW =
  'rounded-[inherit] px-3 py-2 focus-visible:-outline-offset-2 ready:hover:bg-surface-hover transition-colors';

/**
 * Something folded under a line that says what it is. It is a `<details>`, so find in page opens
 * it, and a script that must show what is inside may set its `open`. What it displaces slides, as
 * with `Disclosing`.
 *
 * It keeps its own state. `open`, where given, is how it starts, and a change of it opens or closes
 * it. With `onOpenChange` the caller holds the state instead.
 */
export function Disclosure({
  summary,
  open,
  onOpenChange,
  held = false,
  row = false,
  danger = false,
  chevron = 'start',
  className = '',
  summaryClassName = '',
  bodyClassName = '',
  children,
  ...marks
}: {
  summary: ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** It must stay as it is, such as while something in it is unsaved. */
  held?: boolean;
  /** The summary is a full-width row rather than a line of words. */
  row?: boolean;
  /** What it opens does something destructive: its words are red, under the pointer too. */
  danger?: boolean;
  chevron?: 'start' | 'end';
  className?: string;
  summaryClassName?: string;
  bodyClassName?: string;
  children: ReactNode;
} & { [mark: `data-${string}`]: string | undefined }) {
  const ink = danger ? 'text-status-error' : row ? '' : 'ready:hover:text-foreground';
  const mark = <DisclosureChevron className="text-muted" />;
  return (
    <Disclosing
      as="details"
      open={open}
      className={className}
      onToggle={(event) => {
        // The browser also opens it, for find in page or a link.
        const shown = (event.currentTarget as HTMLDetailsElement).open;
        if (shown !== (open ?? false)) onOpenChange?.(shown);
      }}
      {...marks}
    >
      <summary
        aria-disabled={held || undefined}
        onClick={(event) => {
          if (held || onOpenChange) {
            // State, not the browser, toggles it, so a render never undoes a click.
            event.preventDefault();
            if (!held) onOpenChange?.(!open);
          } else if (event.currentTarget.parentElement) {
            glideHolder(event.currentTarget.parentElement);
          }
        }}
        className={`ui-focus-ring ${DISCLOSURE_SUMMARY} aria-disabled:cursor-default [@media(pointer:coarse)]:min-h-11 ${row ? ROW : LINE} ${ink} ${summaryClassName}`}
      >
        {chevron === 'start' ? mark : null}
        {summary}
        {chevron === 'end' ? mark : null}
      </summary>
      <div data-disclosure-body="" className={bodyClassName}>
        {children}
      </div>
    </Disclosing>
  );
}
