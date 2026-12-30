'use client';

import { useRef } from 'react';
import { useT } from '@/components/providers';
import { StatusGlyph, type StatusMark } from '@/components/ui/StatusGlyph';

import { isSuccessfulState } from '../conversationJob';
import { runWaitsForSignIn, waitsForSignIn } from '../runState';
import { useRowRun, type ShownRun } from '../shownRun';
import { activityLabel } from './relativeTime';

export type RowStatus =
  | 'review'
  | 'queued'
  | 'running'
  | 'failed'
  | 'signIn'
  | 'stopped'
  | 'done'
  | 'idle';

/** What a row's folded forks are doing, when that counts for the row's mark. */
export type ForksStatus = 'review' | 'signIn' | 'running' | 'queued';

/** Whether one of the results to read is a failure. */
export type ForksUnread = 'failed' | 'unread';

type StatusJob = Pick<ShownRun, 'state' | 'conversationState' | 'failureCause' | 'signInWait'>;

/**
 * The conversation's activity and, for one at rest, how its latest turn ended. `needs_review` is
 * done as well, and waiting for the owner's sign-in is not a failure.
 */
export function rowStatus(job: StatusJob): RowStatus {
  if (runWaitsForSignIn(job) || waitsForSignIn(job, true)) return 'signIn';
  if (job.conversationState !== 'idle') return job.conversationState;
  if (job.state === 'cancelled') return 'stopped';
  if (isSuccessfulState(job.state)) return 'done';
  return 'idle';
}

interface RowNews {
  /** The run waits for an answer to a question. */
  review?: boolean;
  /** The latest turn ended and its owner has not opened it since. */
  unread?: boolean;
  forks?: ForksStatus;
  /** A result to read that a folded fork has. */
  forksUnread?: ForksUnread;
  /** When the conversation last moved; the words leave the time out when unknown. */
  since?: string | null;
}

const waits = (status?: string) => status === 'review' || status === 'signIn';

/**
 * The one mark a row has: the first of what its owner should know that holds. Nothing for a turn
 * that is done once it is read, or that its owner stopped, since neither asks for anything. A
 * failure that was read gives way to the folded forks' news.
 */
function rowMark(own: RowStatus, { unread, forks, forksUnread }: RowNews): StatusMark | null {
  if (waits(own) || waits(forks)) return 'needsYou';
  if (own === 'running') return own;
  if (own === 'queued') return forks ?? own;
  if (own === 'failed' && unread) return own;
  if (forksUnread) return forksUnread;
  if (unread && own !== 'stopped') return 'unread';
  return forks ?? (own === 'failed' ? own : null);
}

/**
 * How a row stands: its own state, its one mark, and the words that say everything the mark leaves
 * out, such as `Unread result. Done · 3m ago`. The row of the conversation the task page shows
 * follows the page's turn (`shownRun`), so the two show a run's end together.
 */
export function useRowState(job: ShownRun, news: RowNews) {
  const t = useT();
  const rested = rowStatus(useRowRun(job));
  const status = news.review ? 'review' : rested;
  const { since, unread, forks, forksUnread } = news;
  const state = t(`conversation.state.${status}`);
  const time = activityLabel(since, Date.now(), t, 'ago');
  const then = (first: string, rest: string) => t('sidebar.statusThen', { first, rest });
  let label = time ? t('sidebar.statusAt', { state, time }) : state;
  if (unread) label = then(t('sidebar.unread'), label);
  if (forks || forksUnread) label = t('sidebar.ownStatus', { own: label });
  if (forksUnread) label = then(t(`sidebar.fork.${forksUnread}`), label);
  if (forks) label = then(t(`sidebar.fork.${forks}`), label);
  return { status, mark: rowMark(status, news), label };
}

/**
 * The mark at the end of a sidebar row. A row without one keeps its words for screen readers; `id`
 * lets the row's link take them as its description.
 */
export function ConversationStatusIcon({
  id,
  mark,
  label,
}: {
  id?: string;
  mark: StatusMark | null;
  label: string;
}) {
  // A mark that takes another's place arrives; those a list opens with are just there.
  const seen = useRef(new Set<StatusMark>()).current;
  if (mark) seen.add(mark);
  if (!mark) {
    return (
      <span id={id} className="sr-only">
        {label}
      </span>
    );
  }
  return (
    <span id={id} role="img" aria-label={label} title={label} data-mark={mark} className="shrink-0">
      <span key={mark} className={seen.size > 1 ? 'block ui-icon-in' : 'block'}>
        <StatusGlyph mark={mark} />
      </span>
    </span>
  );
}
