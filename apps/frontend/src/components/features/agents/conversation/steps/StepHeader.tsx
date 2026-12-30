'use client';

// The one line every step's row has, a subagent's too: its mark, title, result and time, in columns
// that meet those of the rows around it.

import type { ReactNode } from 'react';

/** The ink of a failed step: its mark, and why it failed. */
export const FAILED_INK = 'text-status-error';

/**
 * Measured by the row's own width, since a panel beside Chat can leave it a phone's width on a wide
 * screen: the result then takes a second line, under the title.
 */
const COLUMNS =
  'grid-cols-[1rem_minmax(0,1fr)_auto] [@container(min-width:32rem)]:grid-cols-[1rem_fit-content(65%)_minmax(0,1fr)_auto]';
export const STEP_RESULT =
  'col-start-2 -col-end-1 row-start-2 min-w-0 phone:text-[14px] [@container(min-width:32rem)]:col-start-3 [@container(min-width:32rem)]:col-end-4 [@container(min-width:32rem)]:row-start-1';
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
        className={`ui-focus-ring ui-press-wide grid min-h-8 min-w-0 flex-1 items-center gap-x-2.5 gap-y-0.5 rounded-lg px-2.5 py-1.5 text-left text-[14px] leading-5 phone:text-[15px] [@media(pointer:coarse)]:min-h-11 ${COLUMNS}`}
      >
        <span className="flex h-5 w-4 items-center justify-center">{mark}</span>
        <span
          data-step-title=""
          // Without a result to its right, a title may take its room.
          className={`min-w-0 truncate text-foreground ${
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
export function RunningDot() {
  return (
    <span
      aria-hidden="true"
      data-running=""
      className="ui-pulse h-2 w-2 rounded-full bg-status-info motion-reduce:animate-none"
    />
  );
}

/**
 * The ground a group's steps share, raised in the dark as the reader's own messages are. It reaches
 * past the text's column, so the marks and words on it stay in line with the prose around it: on a
 * phone to both edges of the screen, as an answer's code does (`design/styles/reading.css`).
 */
const GROUND =
  'ui-step-ground -mx-2.5 bg-surface-muted px-2.5 dark:bg-surface-raised sm:-mx-3.5 sm:px-3.5';
/**
 * Open at its end while the live line stands there, on `GROUND_END`. `flow-root` keeps the space
 * under the last row's evidence on it then.
 */
export const GROUP_GROUND = `flow-root mb-2 mt-2.5 rounded-xl py-1 has-[+[data-ground-end]]:mb-0 has-[+[data-ground-end]]:rounded-b-none has-[+[data-ground-end]]:pb-0 ${GROUND}`;
/** The end of the ground of the group above, under a line with `data-ground-end`. */
export const GROUND_END = `mb-2 rounded-b-xl pb-1 ${GROUND}`;
/** Where a step's evidence stands: under its row, level with the title. */
export const EVIDENCE_PLACE = 'mb-2.5 min-w-0 sm:ml-[26px]';
/** The ground of evidence: the page's own, sunk into the group's. */
export const EVIDENCE_GROUND = 'overflow-hidden rounded-lg bg-surface';
