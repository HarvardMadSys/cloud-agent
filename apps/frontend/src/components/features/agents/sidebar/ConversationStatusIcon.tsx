'use client';

import { useT } from '@/components/providers';

import { isSuccessfulState } from '../conversationJob';
import { useRowRun, type ShownRun } from '../shownRun';
import { TONE_TEXT } from '../stateTones';
import { activityLabel } from './relativeTime';

type RowStatus = 'queued' | 'running' | 'failed' | 'signIn' | 'stopped' | 'done' | 'idle';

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
 * What a sidebar row's icon says: the conversation's activity and, for one at
 * rest, how its latest turn ended. A turn that finished without a pull request
 * (`needs_review`) is done as well. One whose agent waits for its owner's
 * sign-in to their own plan has not gone wrong: signing in is its next step.
 */
function rowStatus(job: StatusJob): RowStatus {
  if (job.conversationState === 'failed' && job.failureCause === 'subscription_sign_in_required') {
    return 'signIn';
  }
  if (job.conversationState !== 'idle') return job.conversationState;
  if (job.state === 'cancelled') return 'stopped';
  if (isSuccessfulState(job.state)) return 'done';
  return 'idle';
}

type StatusJob = Pick<ShownRun, 'state' | 'conversationState' | 'failureCause'>;

const SLOT = 'flex h-3 w-3 shrink-0 items-center justify-center';

function stroke(path: string, className: string) {
  return (
    <svg className={`h-3 w-3 ${className}`} viewBox="0 0 12 12" fill="none" aria-hidden="true">
      <path
        d={path}
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** A ring with something inside it, drawn thinner so the inside stays legible. */
function ring(inside: React.ReactNode, className = TONE_TEXT.quiet) {
  return (
    <svg className={`h-3 w-3 ${className}`} viewBox="0 0 12 12" fill="none" aria-hidden="true">
      <circle cx="6" cy="6" r="4.75" stroke="currentColor" strokeWidth={1.3} />
      {inside}
    </svg>
  );
}

/**
 * The shape and colour of each state: green for done, amber for stopped, red
 * for failed and blue for running, whose glyph pulses (`PULSE`); queued and
 * idle stay grey. The colours are the header pill's (`stateTones`). None is a
 * plain dot or square: the row's unread mark is a dot, and a grey square for
 * a stopped run read as one. Done and stopped were both grey, and told apart
 * only by a small check or ring.
 */
const GLYPHS: Record<RowStatus, React.ReactNode> = {
  done: stroke('M2.5 6.5 5 9l4.5-5.5', TONE_TEXT.success),
  failed: stroke('m3.5 3.5 5 5m0-5-5 5', TONE_TEXT.error),
  // A dot in a ring, like the header's pulsing dot for a live run.
  running: ring(<circle cx="6" cy="6" r="2.1" fill="currentColor" />, TONE_TEXT.live),
  // An exclamation mark in an amber ring: the agent waits for its owner to
  // sign in to their plan, which is the next step, not a failure.
  signIn: ring(
    <path d="M6 3.5v3M6 8.4v.1" stroke="currentColor" strokeWidth={1.3} strokeLinecap="round" />,
    TONE_TEXT.warning,
  ),
  // A stop button: a square inside a ring.
  stopped: ring(
    <rect x="4.1" y="4.1" width="3.8" height="3.8" rx="0.6" fill="currentColor" />,
    TONE_TEXT.warning,
  ),
  // A clock: waiting for a host to start the turn.
  queued: ring(
    <path
      d="M6 3.6V6l1.6 1.1"
      stroke="currentColor"
      strokeWidth={1.3}
      strokeLinecap="round"
      strokeLinejoin="round"
    />,
  ),
  idle: stroke('M3.5 6h5', TONE_TEXT.quiet),
};

/**
 * A running conversation's glyph pulses, no fainter than 70% so its blue keeps
 * 3:1 on the sidebar, except where the reader asked for reduced motion.
 */
const PULSE = 'ui-pulse motion-reduce:animate-none';

/**
 * The state icon at the start of a sidebar row: a pulsing blue dot in a ring
 * while running, a clock while queued, a green check when done, an amber stop
 * button when stopped, a red cross when failed, an amber exclamation mark
 * while waiting for a sign-in and a dash when idle. Its label, also its
 * tooltip, names the state and when the conversation last moved
 * ("Stopped · 14h ago"); `id` lets the row's link take it as its description.
 * The row of the conversation the task page shows reads the page's turn
 * (`shownRun`), so the two show a run's end together.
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
  const status = rowStatus(useRowRun(job));
  const state = t(ROW_STATUS_KEYS[status]);
  const time = activityLabel(since, Date.now(), t, 'ago');
  const label = time ? t('sidebar.statusAt', { state, time }) : state;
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
