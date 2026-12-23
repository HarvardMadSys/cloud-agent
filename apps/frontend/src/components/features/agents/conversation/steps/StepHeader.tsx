'use client';

// The one line every step's row has, a subagent's too: its mark, title, result and time, in columns
// that meet those of the rows around it.

import type { ReactNode } from 'react';

/** The ink of a failed step: its mark, and why it failed. */
export const FAILED_INK = 'text-rose-700 dark:text-rose-400';

/**
 * Measured by the row's own width, since a panel beside Chat can leave it a phone's width on a wide
 * screen: the result then takes a second line, under the title.
 */
const COLUMNS =
  'grid-cols-[1rem_minmax(0,1fr)_auto] [@container(min-width:32rem)]:grid-cols-[1rem_fit-content(65%)_minmax(0,1fr)_auto]';
export const STEP_RESULT =
  'col-start-2 -col-end-1 row-start-2 min-w-0 [@container(min-width:32rem)]:col-start-3 [@container(min-width:32rem)]:col-end-4 [@container(min-width:32rem)]:row-start-1';
const TIME =
  'col-start-3 row-start-1 whitespace-nowrap text-[13px] tabular-nums text-muted [@container(min-width:32rem)]:col-start-4';

export interface StepHeaderProps {
  open: boolean;
  /** The id of what it opens. */
  controls: string;
  onToggle: () => void;
  /** The whole call, for a tooltip. */
  tooltip: string;
  mark: ReactNode;
  title: string;
  /** Read out after the title, and not drawn. */
  note?: string;
  /** Drawn in `STEP_RESULT`'s place. */
  result?: ReactNode;
  time?: ReactNode;
  /** Beside the toggle, where a press does something else. */
  actions?: ReactNode;
}

export function StepHeader({
  open,
  controls,
  onToggle,
  tooltip,
  mark,
  title,
  note,
  result,
  time,
  actions,
}: StepHeaderProps) {
  return (
    <div className="-mx-2.5 flex items-center rounded-lg transition-colors [container-type:inline-size] hover:bg-surface-hover">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={controls}
        title={tooltip}
        onClick={onToggle}
        className={`ui-focus-ring ui-press-wide grid min-h-[38px] min-w-0 flex-1 items-center gap-x-2.5 gap-y-0.5 rounded-lg px-2.5 py-1.5 text-left text-[14px] leading-5 [@media(pointer:coarse)]:min-h-11 ${COLUMNS}`}
      >
        <span className="flex h-5 w-4 items-center justify-center">{mark}</span>
        <span
          // Without a result to its right, a title may take its room.
          className={`min-w-0 truncate font-medium text-foreground ${
            result ? '' : '[@container(min-width:32rem)]:col-span-2'
          }`}
        >
          {title}
        </span>
        {note ? (
          <>
            {' '}
            <span className="sr-only">{note}</span>{' '}
          </>
        ) : null}
        {result}
        {time ? <span className={TIME}>{time}</span> : null}
      </button>
      {actions}
    </div>
  );
}

/** Pulses in a running step's mark. Blue, as everywhere a run is under way. */
export function RunningDot({ className = 'bg-blue-500' }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-running=""
      className={`ui-pulse h-2 w-2 rounded-full motion-reduce:animate-none ${className}`}
    />
  );
}

/** Where a step's evidence stands: under its row, level with the title. */
export const EVIDENCE_PLACE = 'mb-3.5 mt-0.5 min-w-0 sm:ml-[26px]';
/** The ground of evidence, raised in the dark as the reader's own messages are. */
export const EVIDENCE_GROUND = 'rounded-lg bg-surface-muted dark:bg-surface-raised';
