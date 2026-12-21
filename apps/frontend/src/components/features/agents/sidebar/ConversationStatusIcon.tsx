'use client';

import { useT } from '@/components/providers';

import { isSuccessfulState } from '../conversationJob';
import { waitsForSignIn } from '../runState';
import { useRowRun, type ShownRun } from '../shownRun';
import { TONE_TEXT } from '../stateTones';
import { activityLabel } from './relativeTime';

export type RowStatus = 'queued' | 'running' | 'failed' | 'signIn' | 'stopped' | 'done' | 'idle';

const ROW_STATUS_KEYS = {
  queued: 'conversation.state.queued',
  running: 'conversation.state.running',
  failed: 'conversation.state.failed',
  signIn: 'conversation.state.signIn',
  stopped: 'conversation.state.stopped',
  done: 'conversation.state.done',
  idle: 'conversation.state.idle',
} as const;

/**
 * What a sidebar row's mark says: the conversation's activity and, for one at
 * rest, how its latest turn ended. A turn that finished without a pull request
 * (`needs_review`) is done as well. One whose agent waits for its owner's
 * sign-in to their own plan has not gone wrong: signing in is its next step.
 * The header's pill says the same (`waitsForSignIn`). The turn a row reads is
 * the newest its list has read, or the open page's when that is the same turn
 * or a later one (`useRowRun`), so it is the conversation's latest.
 */
function rowStatus(job: StatusJob): RowStatus {
  if (waitsForSignIn(job, true)) return 'signIn';
  if (job.conversationState !== 'idle') return job.conversationState;
  if (job.state === 'cancelled') return 'stopped';
  if (isSuccessfulState(job.state)) return 'done';
  return 'idle';
}

type StatusJob = Pick<ShownRun, 'state' | 'conversationState' | 'failureCause'>;

/**
 * The state a row shows, read as the row's icon reads it: the row of the
 * conversation the task page shows follows the page's turn (`shownRun`), so
 * the two show a run's end together.
 */
export function useRowStatus(job: ShownRun): RowStatus {
  return rowStatus(useRowRun(job));
}

/** A state with nothing to tell: nothing has run. */
export function isRestingStatus(status: RowStatus): status is 'idle' {
  return status === 'idle';
}

/** A mark's box is its glyph's: 10px, or 6px for the stopped ring. */
const SLOT = 'flex shrink-0 items-center justify-center';

function stroke(path: string, className: string) {
  return (
    <svg className={`h-2.5 w-2.5 ${className}`} viewBox="0 0 12 12" fill="none" aria-hidden="true">
      <path
        d={path}
        stroke="currentColor"
        strokeWidth={1.7}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** A ring with something inside it, drawn thinner so the inside stays legible. */
function ring(inside: React.ReactNode, className = TONE_TEXT.quiet) {
  return (
    <svg className={`h-2.5 w-2.5 ${className}`} viewBox="0 0 12 12" fill="none" aria-hidden="true">
      <circle cx="6" cy="6" r="4.75" stroke="currentColor" strokeWidth={1.4} />
      {inside}
    </svg>
  );
}

/**
 * The shape and colour of each state that has a mark: green for done, amber
 * for stopped, red for failed and blue for running, whose glyph pulses
 * (`PULSE`); queued stays grey. The colours are the header pill's
 * (`stateTones`). A stopped run is a small hollow ring, which the filled dot
 * of an unread result cannot be taken for.
 */
const GLYPHS: Record<Exclude<RowStatus, 'idle'>, React.ReactNode> = {
  // A finished task keeps its check: the list is where a reader looks for
  // which tasks are done, and no mark would read the same as nothing run.
  done: stroke('M2.5 6.5 5 9l4.5-5.5', TONE_TEXT.success),
  failed: stroke('m3 3 6 6m0-6-6 6', TONE_TEXT.error),
  // A dot in a ring, like the header's pulsing dot for a live run.
  running: ring(<circle cx="6" cy="6" r="2.1" fill="currentColor" />, TONE_TEXT.live),
  // An exclamation mark in an amber ring: the agent waits for its owner to
  // sign in to their plan, which is the next step, not a failure.
  signIn: ring(
    <path d="M6 3.5v3M6 8.4v.1" stroke="currentColor" strokeWidth={1.4} strokeLinecap="round" />,
    TONE_TEXT.warning,
  ),
  // 6px across, the unread dot's size, with a 1.5px line.
  stopped: (
    <svg
      className={`h-1.5 w-1.5 ${TONE_TEXT.warning}`}
      viewBox="0 0 6 6"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="3" cy="3" r="2.25" stroke="currentColor" strokeWidth={1.5} />
    </svg>
  ),
  // A clock: waiting for a host to start the turn.
  queued: ring(
    <path
      d="M6 3.6V6l1.6 1.1"
      stroke="currentColor"
      strokeWidth={1.4}
      strokeLinecap="round"
      strokeLinejoin="round"
    />,
  ),
};

/**
 * A running conversation's glyph pulses, no fainter than 70% so its blue keeps
 * 3:1 on the sidebar, except where the reader asked for reduced motion.
 */
const PULSE = 'ui-pulse motion-reduce:animate-none';

/**
 * The state mark at the end of a sidebar row, before its time: a green check
 * when done, a pulsing blue dot in a ring while running, a clock while queued,
 * an amber hollow ring when stopped, a red cross when failed and an amber
 * exclamation mark while waiting for a sign-in. A conversation in which
 * nothing has run carries no mark. Its label, also its tooltip, names the state and when the
 * conversation last moved ("Stopped · 14h ago"); `id` lets the row's link take
 * it as its description, which a row at rest keeps as hidden text. The row of
 * the conversation the task page shows reads the page's turn (`shownRun`), so
 * the two show a run's end together.
 */
export function ConversationStatusIcon({
  job,
  since,
  id,
}: {
  job: ShownRun;
  /** When the conversation last moved; the label leaves the time out when unknown. */
  since?: string | null;
  id?: string;
}) {
  const t = useT();
  const status = useRowStatus(job);
  const state = t(ROW_STATUS_KEYS[status]);
  const time = activityLabel(since, Date.now(), t, 'ago');
  const label = time ? t('sidebar.statusAt', { state, time }) : state;
  if (isRestingStatus(status)) {
    return (
      <span id={id} className="sr-only">
        {label}
      </span>
    );
  }
  return (
    <span
      id={id}
      role="img"
      aria-label={label}
      title={label}
      className={status === 'running' ? `${SLOT} ${PULSE}` : SLOT}
    >
      {GLYPHS[status]}
    </span>
  );
}
