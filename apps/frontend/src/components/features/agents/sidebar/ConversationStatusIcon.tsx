'use client';

import { useT } from '@/components/providers';

import { isSuccessfulState } from '../conversationJob';
import { runWaitsForSignIn, waitsForSignIn } from '../runState';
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

/** What a row's folded forks are doing, when it shows that in place of its own state. */
type ForksStatus = 'review' | 'signIn' | 'running' | 'queued';

const FORKS_STATUS_KEYS = {
  review: 'sidebar.forkWaiting',
  signIn: 'sidebar.forkSignIn',
  running: 'sidebar.forkRunning',
  queued: 'sidebar.forkQueued',
} as const;

/**
 * What a sidebar row's mark says: the conversation's activity and, for one at rest, how its latest
 * turn ended. `needs_review` is done as well, and waiting for the owner's sign-in is not a failure.
 */
function rowStatus(job: StatusJob): RowStatus {
  if (runWaitsForSignIn(job) || waitsForSignIn(job, true)) return 'signIn';
  if (job.conversationState !== 'idle') return job.conversationState;
  if (job.state === 'cancelled') return 'stopped';
  if (isSuccessfulState(job.state)) return 'done';
  return 'idle';
}

type StatusJob = Pick<ShownRun, 'state' | 'conversationState' | 'failureCause' | 'signInWait'>;

/**
 * The row of the conversation the task page shows follows the page's turn (`shownRun`), so the two
 * show a run's end together.
 */
export function useRowStatus(job: ShownRun): RowStatus {
  return rowStatus(useRowRun(job));
}

/** Every mark is centred in one 10px box, so the 6px stopped ring lines up with the others. */
const SLOT = 'flex h-2.5 w-2.5 shrink-0 items-center justify-center';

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

/** The mark of a run that waits for an answer. */
export const REVIEW_MARK = (
  <span
    aria-hidden="true"
    className="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-full bg-status-warning/10 text-[10px] font-bold text-status-warning"
  >
    !
  </span>
);

/** The colours are the header pill's (`stateTones`). */
const GLYPHS: Record<Exclude<RowStatus, 'idle'> | ForksStatus, React.ReactNode> = {
  review: REVIEW_MARK,
  done: stroke('M2.5 6.5 5 9l4.5-5.5', TONE_TEXT.success),
  failed: stroke('m3 3 6 6m0-6-6 6', TONE_TEXT.error),
  running: ring(<circle cx="6" cy="6" r="2.1" fill="currentColor" />, TONE_TEXT.live),
  signIn: ring(
    <path d="M6 3.5v3M6 8.4v.1" stroke="currentColor" strokeWidth={1.4} strokeLinecap="round" />,
    TONE_TEXT.warning,
  ),
  // A small hollow ring, which the filled dot of an unread result cannot be taken for.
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

/** No fainter than 70%, so its blue keeps 3:1 on the sidebar. */
const PULSE = 'ui-pulse motion-reduce:animate-none';

/**
 * The state mark at the end of a sidebar row. Its label, also its tooltip, names the state and when
 * the conversation last moved; `id` lets the row's link take it as its description.
 */
export function ConversationStatusIcon({
  job,
  since,
  id,
  forks,
  forksUnread = false,
}: {
  job: ShownRun;
  /** When the conversation last moved; the label leaves the time out when unknown. */
  since?: string | null;
  id?: string;
  /** Shown in place of the row's own state, which the label then adds. */
  forks?: ForksStatus;
  /** Whether a folded fork has a result to read, which the label says. */
  forksUnread?: boolean;
}) {
  const t = useT();
  const own = useRowStatus(job);
  const status = forks ?? own;
  const state = t(ROW_STATUS_KEYS[own]);
  const time = activityLabel(since, Date.now(), t, 'ago');
  const ownLabel = time ? t('sidebar.statusAt', { state, time }) : state;
  const label = [
    ...(forks ? [t(FORKS_STATUS_KEYS[forks])] : []),
    ...(forksUnread ? [t('sidebar.forkUnread')] : []),
  ].reduceRight(
    (rest, forksLabel) => t('sidebar.forkStatusThen', { forks: forksLabel, rest }),
    forks || forksUnread ? t('sidebar.ownStatus', { own: ownLabel }) : ownLabel,
  );
  if (status === 'idle') {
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
