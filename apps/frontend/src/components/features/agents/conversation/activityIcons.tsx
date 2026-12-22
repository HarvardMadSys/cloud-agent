// The icons of the transcript's activity: the chevron that opens a disclosure,
// the kind of tool a call used, the mark of how it ended, and a subagent.

import type { ReactNode } from 'react';

import type { ToolKind } from './toolSummary';
import { useChanged } from './useArrivals';

export function Chevron({ className = '' }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      className={`h-4 w-4 ${className}`}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m9 18 6-6-6-6" />
    </svg>
  );
}

/** Each kind's outline, drawn on a 24px grid. */
const TOOL_PATHS: Record<ToolKind, string> = {
  read: 'M14 3H7a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7l-4-4Zm0 0v4h4M9.5 12h5m-5 4h5',
  search: 'M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14Zm9 2-4.05-4.05',
  command:
    'm7 8 4 4-4 4m6 0h4M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Z',
  edit: 'M16.86 4.49a1.5 1.5 0 0 1 2.12 0l.53.53a1.5 1.5 0 0 1 0 2.12L8.53 18.12 4 19.5l1.38-4.53L16.86 4.49Z',
  web: 'M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Zm-9-9h18M12 3c2.3 2.4 3.5 5.4 3.5 9s-1.2 6.6-3.5 9c-2.3-2.4-3.5-5.4-3.5-9s1.2-6.6 3.5-9Z',
  subagent:
    'M12 4v3M8 7h8a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H8a3 3 0 0 1-3-3v-6a3 3 0 0 1 3-3Zm1.5 6v1.5m5-1.5v1.5M2.5 12v3m19-3v3',
  tasks: 'm4 6 1.5 1.5L8 5m3 1h9M4 12l1.5 1.5L8 11m3 1h9M4 18l1.5 1.5L8 17m3 1h9',
  mcp: 'M9 3v4m6-4v4M7 7h10v3a5 5 0 0 1-10 0V7Zm5 8v6',
  other: 'M14.7 6.3a5 5 0 0 0-6.4 6.4l-5 5a2.12 2.12 0 0 0 3 3l5-5a5 5 0 0 0 6.4-6.4l-3 3-3-3 3-3Z',
};

export function ToolIcon({ kind, className = '' }: { kind: ToolKind; className?: string }) {
  return (
    <svg
      aria-hidden="true"
      data-tool-kind={kind}
      className={`h-4 w-4 shrink-0 ${className || 'text-gray-500 dark:text-gray-400'}`}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={kind === 'subagent' ? 1.8 : 2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d={TOOL_PATHS[kind]} />
    </svg>
  );
}

/** How a call ended, as its record says; never derived from its name or output. */
export type CallOutcome =
  | 'received'
  | 'failed'
  | 'skipped'
  | 'waiting'
  | 'stopped'
  | 'cancelled'
  | 'not_recorded'
  | 'unknown';

// Each ink reads at AA on a chip's ground in both themes, its tint included:
// `text-muted` is 4.8:1 or more on gray-100, violet-50, rose-50 and amber-50,
// rose-700 5.7:1 and amber-700 4.6:1. A stopped, cancelled or skipped call is
// grey: stopping one is not a fault, and neither is an edit with nothing to change.
const OUTCOME_TONES: Record<CallOutcome, string> = {
  received: 'text-muted',
  failed: 'text-rose-700 dark:text-rose-400',
  skipped: 'text-muted',
  waiting: 'text-amber-700 dark:text-amber-400',
  stopped: 'text-muted',
  cancelled: 'text-muted',
  not_recorded: 'text-muted',
  unknown: 'text-muted',
};

/** Each outcome's mark; a received result has none, since receiving one says nothing of success. */
const OUTCOME_GLYPHS: Record<Exclude<CallOutcome, 'received'>, ReactNode> = {
  failed: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="m9.25 9.25 5.5 5.5m0-5.5-5.5 5.5" />
    </>
  ),
  // Skip forward: the call had nothing to do.
  skipped: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="m9.5 9 3 3-3 3M14.5 9v6" />
    </>
  ),
  // A ring with a turning arc; it holds still for a reader who asked for less motion.
  waiting: (
    <g className="origin-center animate-spin motion-reduce:animate-none">
      <circle cx="12" cy="12" r="8" className="opacity-25" />
      <path d="M12 4a8 8 0 0 1 8 8" />
    </g>
  ),
  // The square of the Stop button, in the ring every ending has.
  stopped: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <rect x="9.5" y="9.5" width="5" height="5" rx="0.75" />
    </>
  ),
  cancelled: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M8.5 12h7" />
    </>
  ),
  unknown: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M9.75 9.75a2.25 2.25 0 1 1 3.1 2.08c-.5.2-.85.68-.85 1.22v.45M12 16.5h.01" />
    </>
  ),
  not_recorded: <circle cx="12" cy="12" r="8" strokeDasharray="2.5 3" />,
};

/**
 * The mark of how a call ended, with its words: shown beside the mark, or read
 * only by assistive technology where the mark says enough.
 */
export function OutcomeMark({
  outcome,
  label,
  showLabel = false,
}: {
  outcome: CallOutcome;
  /** The words for the outcome, in the reader's language. */
  label: string;
  showLabel?: boolean;
}) {
  // The mark a call ends with takes the running one's place; one the page
  // opens on is simply there.
  const ended = useChanged(outcome);
  return (
    <span
      data-outcome={outcome}
      className={`inline-flex shrink-0 items-center gap-1 ${OUTCOME_TONES[outcome]}`}
    >
      {outcome === 'received' ? null : (
        <svg
          key={outcome}
          aria-hidden="true"
          className={`h-3.5 w-3.5 shrink-0 ${ended ? 'ui-icon-in' : ''}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2.25}
          strokeLinecap="round"
          strokeLinejoin="round"
        >
          {OUTCOME_GLYPHS[outcome]}
        </svg>
      )}
      <span className={showLabel ? undefined : 'sr-only'}>{label}</span>
    </span>
  );
}
