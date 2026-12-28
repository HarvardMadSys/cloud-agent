'use client';

import { useRef } from 'react';
import { useT } from '@/components/providers';
import { Spinner } from '@/components/ui/Spinner';

import { isSuccessfulState } from '../conversationJob';
import { runWaitsForSignIn, waitsForSignIn } from '../runState';
import { useRowRun, type ShownRun } from '../shownRun';
import { TONE_TEXT } from '../stateTones';
import { activityLabel } from './relativeTime';

type RowStatus =
  | 'review'
  | 'queued'
  | 'running'
  | 'failed'
  | 'signIn'
  | 'stopped'
  | 'done'
  | 'idle';

const ROW_STATUS_KEYS = {
  review: 'sidebar.waitingForAnswer',
  queued: 'conversation.state.queued',
  running: 'conversation.state.running',
  failed: 'conversation.state.failed',
  signIn: 'conversation.state.signIn',
  stopped: 'conversation.state.stopped',
  done: 'conversation.state.done',
  idle: 'conversation.state.idle',
} as const;

/** What a row's folded forks are doing, when that counts for the row's mark. */
export type ForksStatus = 'review' | 'signIn' | 'running' | 'queued';

const FORKS_STATUS_KEYS = {
  review: 'sidebar.forkWaiting',
  signIn: 'sidebar.forkSignIn',
  running: 'sidebar.forkRunning',
  queued: 'sidebar.forkQueued',
} as const;

type StatusJob = Pick<ShownRun, 'state' | 'conversationState' | 'failureCause' | 'signInWait'>;

/**
 * The conversation's activity and, for one at rest, how its latest turn ended. `needs_review` is
 * done as well, and waiting for the owner's sign-in is not a failure.
 */
function rowStatus(job: StatusJob): RowStatus {
  if (runWaitsForSignIn(job) || waitsForSignIn(job, true)) return 'signIn';
  if (job.conversationState !== 'idle') return job.conversationState;
  if (job.state === 'cancelled') return 'stopped';
  if (isSuccessfulState(job.state)) return 'done';
  return 'idle';
}

/**
 * The row of the conversation the task page shows follows the page's turn (`shownRun`), so the two
 * show a run's end together.
 */
export function useRowStatus(job: ShownRun): RowStatus {
  return rowStatus(useRowRun(job));
}

type RowMark = 'needsYou' | 'failed' | 'unread' | 'running' | 'queued';

interface RowNews {
  /** The run waits for an answer to a question. */
  review?: boolean;
  /** The latest turn ended and its owner has not opened it since. */
  unread?: boolean;
  forks?: ForksStatus;
  /** Whether a folded fork has a result to read. */
  forksUnread?: boolean;
}

/**
 * The one mark a row has: the first of what its owner should know that holds. Nothing for a turn
 * that is done or was stopped once it is read, since neither asks for anything. A failure that was
 * read gives way to the folded forks' news.
 */
function rowMark(own: RowStatus, { unread, forks, forksUnread }: RowNews): RowMark | null {
  if (own === 'review' || own === 'signIn' || forks === 'review' || forks === 'signIn')
    return 'needsYou';
  if (own === 'running') return 'running';
  if (own === 'queued') return forks ?? 'queued';
  if (own === 'failed' && unread) return 'failed';
  if (unread || forksUnread) return 'unread';
  if (forks) return forks;
  return own === 'failed' ? 'failed' : null;
}

/** Every mark is centred in one 12px box, so they stand in a column. */
const SLOT = 'flex h-3 w-3 shrink-0 items-center justify-center';

function glyph(className: string, shape: React.ReactNode) {
  return (
    <svg className={`h-3 w-3 ${className}`} viewBox="0 0 12 12" fill="none" aria-hidden="true">
      {shape}
    </svg>
  );
}

/**
 * Told apart by shape as well as colour. Only a mark that asks for its owner has a colour; one of
 * work that goes on by itself is quiet, and turns as a folded project's does.
 */
const GLYPHS: Record<RowMark, React.ReactNode> = {
  // The `!` is cut out of the disc, so it is legible on every ground in both themes.
  needsYou: glyph(
    TONE_TEXT.warning,
    <path
      fill="currentColor"
      fillRule="evenodd"
      d="M6 0a6 6 0 1 1 0 12A6 6 0 0 1 6 0Zm0 2.6a.8.8 0 0 0-.8.8v2.9a.8.8 0 0 0 1.6 0V3.4a.8.8 0 0 0-.8-.8Zm0 5.2a.9.9 0 1 0 0 1.8.9.9 0 0 0 0-1.8Z"
    />,
  ),
  failed: glyph(
    TONE_TEXT.error,
    <path
      d="m2.75 2.75 6.5 6.5m0-6.5-6.5 6.5"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
    />,
  ),
  unread: glyph('text-status-info', <circle cx="6" cy="6" r="4" fill="currentColor" />),
  running: <Spinner className={TONE_TEXT.quiet} />,
  queued: glyph(
    TONE_TEXT.quiet,
    <>
      <circle cx="6" cy="6" r="5.4" stroke="currentColor" strokeWidth={1.2} />
      <path
        d="M6 3.25V6l1.75 1.25"
        stroke="currentColor"
        strokeWidth={1.2}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </>,
  ),
};

/** How a row stands in words, such as `Unread result. Done · 3m ago`. */
export function useRowLabel({
  own,
  since,
  unread,
  forks,
  forksUnread,
}: Omit<RowNews, 'review'> & { own: RowStatus; since?: string | null }): string {
  const t = useT();
  const state = t(ROW_STATUS_KEYS[own]);
  const time = activityLabel(since, Date.now(), t, 'ago');
  const at = time ? t('sidebar.statusAt', { state, time }) : state;
  const ownLabel = unread ? t('sidebar.statusThen', { first: t('sidebar.unread'), rest: at }) : at;
  return [
    ...(forks ? [t(FORKS_STATUS_KEYS[forks])] : []),
    ...(forksUnread ? [t('sidebar.forkUnread')] : []),
  ].reduceRight(
    (rest, first) => t('sidebar.statusThen', { first, rest }),
    forks || forksUnread ? t('sidebar.ownStatus', { own: ownLabel }) : ownLabel,
  );
}

/**
 * The mark at the end of a sidebar row. Its label, also its tooltip, says everything the mark
 * leaves out: how the row stands, whether its result is unread, what its folded forks are doing and
 * when it last moved. A row without a mark keeps the label for screen readers; `id` lets the row's
 * link take it as its description.
 */
export function ConversationStatusIcon({
  job,
  since,
  id,
  review = false,
  unread = false,
  forks,
  forksUnread = false,
}: {
  job: ShownRun;
  /** When the conversation last moved; the label leaves the time out when unknown. */
  since?: string | null;
  id?: string;
} & RowNews) {
  const rested = useRowStatus(job);
  const own = review ? 'review' : rested;
  const mark = rowMark(own, { unread, forks, forksUnread });
  const label = useRowLabel({ own, since, unread, forks, forksUnread });
  // A mark that takes another's place arrives; those a list opens with are just there.
  const last = useRef(mark);
  const changed = useRef(false);
  if (last.current !== mark) {
    last.current = mark;
    changed.current = true;
  }
  if (!mark) {
    return (
      <span id={id} className="sr-only">
        {label}
      </span>
    );
  }
  return (
    <span id={id} role="img" aria-label={label} title={label} data-mark={mark} className={SLOT}>
      <span key={mark} className={changed.current ? 'ui-icon-in' : undefined}>
        {GLYPHS[mark]}
      </span>
    </span>
  );
}
