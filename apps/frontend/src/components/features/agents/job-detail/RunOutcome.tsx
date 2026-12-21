'use client';

import { useId, type ReactNode } from 'react';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { WorkspaceDownloadButton } from '../workspace/TemporaryWorkspace';
import { useT } from '@/components/providers';
import { siteMisconfiguredReason } from '../adapt/jobState';
import { TurnActionRow } from '../conversation/TurnActionRow';
import {
  hasLostContext,
  isActiveJobState,
  isSuccessfulState,
  lostContextCause,
  ownerRunNote,
  workspaceStarted,
} from '../conversationJob';
import type { AgentJob } from '../types';
import type { RunRecovery } from './runRecovery';
import { RunRecoveryActions } from './RunRecoveryActions';

/** Whether a turn offers the workspace's files: a chat stopped before it ran has none. */
export function offersDownload(job: Pick<AgentJob, 'repo' | 'sandboxId' | 'diffFiles'>): boolean {
  return isTemporaryWorkspace(job.repo) && workspaceStarted(job);
}

/** The pull request to show for this turn: its own, or the workspace's latest. */
function turnPullRequestUrl(job: AgentJob): string | undefined {
  return job.prUrl ?? job.workspacePrUrl;
}

/** What lost a chat's session, in the words the card says it with (`lostContextCause`). */
const LOST_SESSION_NOTES = {
  stop: 'outcome.lostAtStop',
  run: 'outcome.lostAtEnd',
  sandbox: 'outcome.sandboxLost',
  unknown: 'outcome.contextLost',
} as const;

function RunGuidance({ job, laterTurn }: { job: AgentJob; laterTurn: boolean }) {
  const t = useT();
  const lost = lostContextCause(job, laterTurn);
  // Says what happened; the message box below offers the way on, a new task.
  if (lost) {
    return (
      <p className="mt-1 text-xs text-gray-600 dark:text-gray-400">{t(LOST_SESSION_NOTES[lost])}</p>
    );
  }
  // Stopped before a host took it: nothing ran, so there is nothing to continue from.
  if (job.state === 'cancelled' && !workspaceStarted(job)) {
    return (
      <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
        {t('outcome.stoppedBeforeStart')}
      </p>
    );
  }
  if (job.state === 'cancelled') {
    return (
      <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
        {t('outcome.stoppedFollowUp')}
      </p>
    );
  }
  if (job.state === 'failed') {
    return (
      <p className="mt-1 text-xs text-gray-500 dark:text-gray-400">
        {t(
          job.failureCause === 'repository_too_large'
            ? 'outcome.repositoryLimit'
            : 'outcome.failedFollowUp',
        )}
      </p>
    );
  }
  return null;
}

export function ReviewButton({ onReview }: { onReview?: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onReview}
      disabled={!onReview}
      title={t(onReview ? 'review.start' : 'review.unavailable')}
      className="rounded-md bg-white dark:bg-gray-900 px-3 py-1.5 text-[13px] font-medium text-gray-700 dark:text-gray-300 shadow-sm ring-1 ring-inset ring-gray-200 dark:ring-white/10 hover:bg-gray-50 dark:hover:bg-white/5 disabled:opacity-40"
    >
      {t('review.tab')}
    </button>
  );
}

export function WatchPullRequestButton({ onWatchPr }: { onWatchPr?: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onWatchPr}
      disabled={!onWatchPr}
      title={t(onWatchPr ? 'watchPr.start' : 'watchPr.unavailable')}
      className="rounded-md bg-white dark:bg-gray-900 px-3 py-1.5 text-[13px] font-medium text-gray-700 dark:text-gray-300 shadow-sm ring-1 ring-inset ring-gray-200 dark:ring-white/10 hover:bg-gray-50 dark:hover:bg-white/5 disabled:opacity-40"
    >
      {t('watchPr.action')}
    </button>
  );
}

/** Opens the workspace's Git view: the changes from the conversation's base, as they are now. */
function ViewChangesButton({
  onOpenDiff,
  describedBy,
}: {
  onOpenDiff: () => void;
  describedBy?: string;
}) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onOpenDiff}
      aria-describedby={describedBy}
      className="rounded-md bg-white dark:bg-gray-900 px-3 py-1.5 text-[13px] font-medium text-gray-700 dark:text-gray-300 shadow-sm ring-1 ring-inset ring-gray-200 dark:ring-white/10 hover:bg-gray-50 dark:hover:bg-white/5"
    >
      {t('outcome.viewChanges')}
    </button>
  );
}

/** Whether a settled turn has anything for `RunActions` to draw. */
function hasRunActions(job: AgentJob): boolean {
  return job.diffFiles.length > 0 || Boolean(turnPullRequestUrl(job)) || offersDownload(job);
}

/** Says that the Git view and the download show the workspace now, not as this turn left it. */
function WorkspaceNowNote({ id }: { id: string }) {
  const t = useT();
  return (
    <p id={id} className="text-[12px] text-muted">
      {t('outcome.workspaceNow')}
    </p>
  );
}

/**
 * A settled turn's actions, in the order every turn's footer shows them. When
 * a later turn exists (the page shows an earlier turn at its own URL), the
 * Git view and download carry the note `StoredTurnActions` gives them.
 */
function RunActions({
  job,
  onOpenDiff,
  onReview,
  onWatchPr,
  laterTurn,
}: {
  job: AgentJob;
  onOpenDiff: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
  laterTurn: boolean;
}) {
  const t = useT();
  const noteId = useId();
  const prUrl = turnPullRequestUrl(job);
  const changes = job.diffFiles.length > 0;
  const download = offersDownload(job);
  const note = laterTurn && (changes || download);
  return (
    <>
      {changes ? (
        <ViewChangesButton onOpenDiff={onOpenDiff} describedBy={note ? noteId : undefined} />
      ) : null}
      {/* A temporary workspace has no repository: its files leave as a download. */}
      {download ? <WorkspaceDownloadButton jobId={job.id} /> : null}
      {prUrl ? (
        <>
          <a
            href={prUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="rounded-md bg-gray-900 dark:bg-gray-100 px-3 py-1.5 text-[13px] font-medium text-white dark:text-gray-900 hover:bg-gray-800 dark:hover:bg-white"
          >
            {t('outcome.openPr')}
          </a>
          <ReviewButton onReview={onReview} />
          <WatchPullRequestButton onWatchPr={onWatchPr} />
        </>
      ) : null}
      {note ? <WorkspaceNowNote id={noteId} /> : null}
    </>
  );
}

/**
 * A stored turn's workspace actions, in the places `RunActions` gives them.
 * Its Git view and download read the conversation's workspace as it is now,
 * not as this turn left it, and a later turn has run or is about to: the note
 * says so, and the Git view's button names it as its description.
 */
export function StoredTurnActions({
  jobId,
  changes,
  download,
  onOpenDiff,
}: {
  jobId: string;
  /** Whether the workspace has changes to show. */
  changes: boolean;
  /** Whether the workspace's files can be downloaded (`offersDownload`). */
  download: boolean;
  onOpenDiff: () => void;
}) {
  const noteId = useId();
  return (
    <>
      {changes ? <ViewChangesButton onOpenDiff={onOpenDiff} describedBy={noteId} /> : null}
      {download ? <WorkspaceDownloadButton jobId={jobId} /> : null}
      <WorkspaceNowNote id={noteId} />
    </>
  );
}

/**
 * The first pull request someone gets: where it is, that merging is theirs,
 * and that the conversation goes on. Said once; later turns get the plain
 * actions. The actions themselves are in the turn's footer, under the card.
 */
function FirstRunOutcome() {
  const t = useT();
  return (
    <div className="mt-6 flex gap-3 rounded-xl border border-gray-200 dark:border-white/10 bg-gray-50 dark:bg-gray-950 px-4 py-3.5">
      <span
        aria-hidden="true"
        className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-emerald-50 text-emerald-600 ring-1 ring-inset ring-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-400 dark:ring-emerald-500/25"
      >
        <svg
          className="h-3.5 w-3.5"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2.5}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="m6 12 4 4 8-9" />
        </svg>
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-gray-900 dark:text-gray-50">
          {t('firstRun.doneTitle')}
        </p>
        <p className="mt-0.5 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
          {t('firstRun.doneBody')}
        </p>
      </div>
    </div>
  );
}

/**
 * A turn the site's own setup made impossible. An alert rather than a run
 * outcome: the owner cannot fix it, and a follow-up fails the same way until
 * an admin finishes setting up the site, which the reason says.
 */
function SiteMisconfiguredAlert({ note }: { note: string | undefined }) {
  const t = useT();
  return (
    <div
      role="alert"
      className="mt-6 rounded-xl border border-amber-200 dark:border-amber-500/25 bg-amber-50 dark:bg-amber-500/10 px-4 py-3"
    >
      <p className="text-sm font-medium text-amber-900 dark:text-amber-200">
        {t('outcome.siteMisconfigured')}
      </p>
      {note ? (
        <p className="mt-0.5 text-xs text-amber-800 dark:text-amber-300 [overflow-wrap:anywhere]">
          {siteMisconfiguredReason(note)}
        </p>
      ) : null}
    </div>
  );
}

/** The sign-in a turn that failed for want of it offers on its card. */
export interface OutcomeSignIn {
  agent: string;
  account: string;
  /**
   * What becomes of the message: sent again by itself once the owner is
   * signed in, or left for them to send again, with its files when it had any.
   */
  resend: 'auto' | 'manual' | 'files';
  onSignIn: () => void;
}

const RESEND_NOTES = {
  auto: 'subscription.failedResends',
  manual: 'subscription.failedSendAgain',
  files: 'subscription.failedSendAgainFiles',
} as const;

/**
 * A turn whose agent was not signed in to its owner's own subscription: on a
 * task's first turn, the sign-in that starts it. The card offers the sign-in
 * itself, which opens the task's Terminal tab with the agent's own login
 * running, and says what then becomes of the message.
 */
function SignInRequiredCard({ job, signIn }: { job: AgentJob; signIn: OutcomeSignIn }) {
  const t = useT();
  // A task's first turn is where its agent's session starts: signing in is its
  // first step, not something that went wrong.
  const starting = job.turnNo === 1;
  return (
    <div className="mt-6 rounded-xl border border-gray-200 dark:border-white/10 bg-gray-50 dark:bg-gray-950 px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-gray-900 dark:text-gray-50">
            {t(starting ? 'subscription.startTitle' : 'subscription.failedTitle', {
              agent: signIn.agent,
              account: signIn.account,
            })}
          </p>
          <p className="mt-0.5 text-xs text-gray-500 dark:text-gray-400">
            {t(
              starting && signIn.resend === 'auto'
                ? 'subscription.startRuns'
                : RESEND_NOTES[signIn.resend],
            )}
          </p>
        </div>
        <button
          type="button"
          onClick={signIn.onSignIn}
          className="rounded-md bg-gray-900 dark:bg-gray-100 px-3 py-1.5 text-[13px] font-medium text-white dark:text-gray-900 hover:bg-gray-800 dark:hover:bg-white"
        >
          {t('subscription.signIn', { account: signIn.account })}
        </button>
      </div>
    </div>
  );
}

/**
 * A turn that failed or was stopped: why, and what the owner can do next.
 * Its changes are the workspace's: the Git view shows every change in it, and
 * the card says so where the turn offers that view.
 */
function StoppedOutcome({
  job,
  signIn,
  laterTurn,
  recovery,
}: {
  job: AgentJob;
  signIn?: OutcomeSignIn;
  laterTurn: boolean;
  recovery?: RunRecovery;
}) {
  const t = useT();
  const runNote = ownerRunNote(job, t('runDetails.failureMissing'));
  if (job.failureCause === 'site_misconfigured') {
    return <SiteMisconfiguredAlert note={runNote} />;
  }
  if (job.failureCause === 'subscription_sign_in_required' && signIn) {
    return <SignInRequiredCard job={job} signIn={signIn} />;
  }
  return (
    <div className="mt-6 rounded-xl border border-gray-200 dark:border-white/10 bg-gray-50 dark:bg-gray-950 px-4 py-3">
      <p className="text-sm font-medium text-gray-900 dark:text-gray-50">
        {t(job.state === 'failed' ? 'outcome.failed' : 'outcome.stopped')}
      </p>
      {runNote ? (
        <p className="mt-0.5 text-xs text-gray-500 dark:text-gray-400 [overflow-wrap:anywhere]">
          {runNote}
        </p>
      ) : null}
      <RunGuidance job={job} laterTurn={laterTurn} />
      {recovery ? <RunRecoveryActions recovery={recovery} /> : null}
      {/* Under an earlier turn the footer's own note says it (`WorkspaceNowNote`). */}
      {job.diffFiles.length > 0 && !laterTurn ? (
        <p className="mt-2 text-xs text-gray-500 dark:text-gray-400">
          {t('outcome.wholeWorkspace')}
        </p>
      ) : null}
    </div>
  );
}

/** What a settled turn's card says above its footer, if anything. */
function OutcomeNotice({
  job,
  signIn,
  firstRun,
  laterTurn,
  recovery,
}: {
  job: AgentJob;
  signIn?: OutcomeSignIn;
  firstRun: boolean;
  laterTurn: boolean;
  recovery?: RunRecovery;
}) {
  const successful = isSuccessfulState(job.state);
  if (!successful) {
    return <StoppedOutcome job={job} signIn={signIn} laterTurn={laterTurn} recovery={recovery} />;
  }
  if (firstRun && job.prUrl) return <FirstRunOutcome />;
  return hasLostContext(job) ? (
    <div className="mt-4">
      <RunGuidance job={job} laterTurn={laterTurn} />
    </div>
  ) : null;
}

/**
 * How the newest turn ends: a settled turn's card, when it has something to
 * say, then the footer every turn has (`TurnActionRow`). While the turn runs
 * the footer shows `status` instead of actions.
 */
export function OutcomeCard({
  job,
  onOpenDiff,
  onReview,
  onWatchPr,
  signIn,
  firstRun = false,
  status,
  onOpenRun,
  laterTurn = false,
  recovery,
}: {
  job: AgentJob;
  onOpenDiff: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
  /** The sign-in a turn that failed for want of it offers, when this chat can. */
  signIn?: OutcomeSignIn;
  firstRun?: boolean;
  /** What the turn is doing, while it runs. */
  status?: ReactNode;
  /** Opens the inspector's Run details on this turn. */
  onOpenRun?: () => void;
  /** A later turn exists, so the workspace may have changed since this one. */
  laterTurn?: boolean;
  /** What a turn that stopped or failed offers on its card (`runRecovery`). */
  recovery?: RunRecovery;
}) {
  const settled = !isActiveJobState(job.state);
  // A pull request is reviewed or watched from a turn that finished; a turn
  // that stopped or failed still links it, with both offers disabled.
  const successful = isSuccessfulState(job.state);
  return (
    <>
      {settled ? (
        <OutcomeNotice
          job={job}
          signIn={signIn}
          firstRun={firstRun}
          laterTurn={laterTurn}
          recovery={recovery}
        />
      ) : null}
      <TurnActionRow
        jobId={job.id}
        status={status}
        actions={
          settled && hasRunActions(job) ? (
            <RunActions
              job={job}
              onOpenDiff={onOpenDiff}
              onReview={successful ? onReview : undefined}
              onWatchPr={successful ? onWatchPr : undefined}
              laterTurn={laterTurn}
            />
          ) : undefined
        }
        onOpenRun={onOpenRun}
      />
    </>
  );
}
