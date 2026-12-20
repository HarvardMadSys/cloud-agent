'use client';

import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { WorkspaceDownloadButton } from '../workspace/TemporaryWorkspace';
import { useT } from '@/components/providers';
import Link from 'next/link';
import { siteMisconfiguredReason } from '../adapt/jobState';
import { hasLostContext, ownerRunNote, workspaceStarted } from '../conversationJob';
import type { AgentJob } from '../types';

/** Whether the card offers the workspace's files: a chat stopped before it ran has none. */
function offersDownload(job: AgentJob): boolean {
  return isTemporaryWorkspace(job.repo) && workspaceStarted(job);
}

/** The pull request to show for this turn: its own, or the workspace's latest. */
function turnPullRequestUrl(job: AgentJob): string | undefined {
  return job.prUrl ?? job.workspacePrUrl;
}

function RunGuidance({ job }: { job: AgentJob }) {
  const t = useT();
  if (hasLostContext(job)) {
    return (
      <div className="mt-2 space-y-2 text-xs text-gray-600 dark:text-gray-400">
        <p>{t('outcome.contextLost')}</p>
        <Link
          href="/"
          className="inline-flex rounded-md bg-white px-3 py-1.5 font-medium text-gray-700 ring-1 ring-gray-200 hover:bg-gray-50 dark:bg-gray-900 dark:text-gray-300 dark:ring-white/10 dark:hover:bg-white/5"
        >
          {t('outcome.newChat')}
        </Link>
      </div>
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

function RunActions({
  job,
  onOpenDiff,
  onReview,
  onWatchPr,
  showChanges = job.diffFiles.length > 0,
}: {
  job: AgentJob;
  onOpenDiff: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
  showChanges?: boolean;
}) {
  const t = useT();
  const prUrl = turnPullRequestUrl(job);
  return (
    <>
      {showChanges ? (
        <button
          type="button"
          onClick={onOpenDiff}
          className="rounded-md bg-white dark:bg-gray-900 px-3 py-1.5 text-[13px] font-medium text-gray-700 dark:text-gray-300 shadow-sm ring-1 ring-inset ring-gray-200 dark:ring-white/10 hover:bg-gray-50 dark:hover:bg-white/5"
        >
          {t('outcome.viewChanges')}
        </button>
      ) : null}
      {/* A temporary workspace has no repository: its files leave as a download. */}
      {offersDownload(job) ? <WorkspaceDownloadButton jobId={job.id} /> : null}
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
    </>
  );
}

/**
 * The first pull request someone gets: where it is, that merging is theirs,
 * and that the conversation goes on. Said once; later turns get the plain
 * actions.
 */
function FirstRunOutcome({
  job,
  onOpenDiff,
  onReview,
  onWatchPr,
}: {
  job: AgentJob;
  onOpenDiff: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
}) {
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
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <RunActions job={job} onOpenDiff={onOpenDiff} onReview={onReview} onWatchPr={onWatchPr} />
        </div>
      </div>
    </div>
  );
}

/**
 * A turn the site's own setup made impossible. An alert rather than a run
 * outcome: the owner cannot fix it, and a follow-up fails the same way until
 * an admin finishes setting up the site, which the reason says.
 */
function SiteMisconfiguredAlert({
  job,
  note,
  onOpenDiff,
}: {
  job: AgentJob;
  note: string | undefined;
  onOpenDiff: () => void;
}) {
  const t = useT();
  return (
    <div
      role="alert"
      className="mt-6 rounded-xl border border-amber-200 dark:border-amber-500/25 bg-amber-50 dark:bg-amber-500/10 px-4 py-3"
    >
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-amber-900 dark:text-amber-200">
            {t('outcome.siteMisconfigured')}
          </p>
          {note ? (
            <p className="mt-0.5 text-xs text-amber-800 dark:text-amber-300 [overflow-wrap:anywhere]">
              {siteMisconfiguredReason(note)}
            </p>
          ) : null}
        </div>
        <RunActions job={job} onOpenDiff={onOpenDiff} />
      </div>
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
 * chat's first turn, the sign-in that starts it. The card offers the sign-in
 * itself, which opens the chat's Terminal tab with the
 * agent's own login running, and says what then becomes of the message.
 */
function SignInRequiredCard({
  job,
  signIn,
  onOpenDiff,
}: {
  job: AgentJob;
  signIn: OutcomeSignIn;
  onOpenDiff: () => void;
}) {
  const t = useT();
  // A chat's first turn is where its agent's session starts: signing in is its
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
        <RunActions job={job} onOpenDiff={onOpenDiff} />
      </div>
    </div>
  );
}

/** A turn that failed or was stopped: why, and what the owner can do next. */
function StoppedOutcome({
  job,
  onOpenDiff,
  signIn,
}: {
  job: AgentJob;
  onOpenDiff: () => void;
  signIn?: OutcomeSignIn;
}) {
  const t = useT();
  const runNote = ownerRunNote(job, t('runDetails.failureMissing'));
  if (job.failureCause === 'site_misconfigured') {
    return <SiteMisconfiguredAlert job={job} note={runNote} onOpenDiff={onOpenDiff} />;
  }
  if (job.failureCause === 'subscription_sign_in_required' && signIn) {
    return <SignInRequiredCard job={job} signIn={signIn} onOpenDiff={onOpenDiff} />;
  }
  return (
    <div className="mt-6 rounded-xl border border-gray-200 dark:border-white/10 bg-gray-50 dark:bg-gray-950 px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-gray-900 dark:text-gray-50">
            {t(job.state === 'failed' ? 'outcome.failed' : 'outcome.stopped')}
          </p>
          {runNote ? (
            <p className="mt-0.5 text-xs text-gray-500 dark:text-gray-400 [overflow-wrap:anywhere]">
              {runNote}
            </p>
          ) : null}
          <RunGuidance job={job} />
        </div>
        <RunActions job={job} onOpenDiff={onOpenDiff} />
      </div>
    </div>
  );
}

export function OutcomeCard({
  job,
  onOpenDiff,
  onReview,
  onWatchPr,
  signIn,
  firstRun = false,
}: {
  job: AgentJob;
  onOpenDiff: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
  /** The sign-in a turn that failed for want of it offers, when this chat can. */
  signIn?: OutcomeSignIn;
  firstRun?: boolean;
}) {
  if (job.state === 'running' || job.state === 'queued') return null;
  const successful = job.state === 'done' || job.state === 'needs_review';
  if (successful) {
    const hasActions =
      job.diffFiles.length > 0 || Boolean(turnPullRequestUrl(job)) || offersDownload(job);
    if (!hasActions && !hasLostContext(job)) return null;
    if (firstRun && job.prUrl)
      return (
        <FirstRunOutcome
          job={job}
          onOpenDiff={onOpenDiff}
          onReview={onReview}
          onWatchPr={onWatchPr}
        />
      );
    return (
      <div className="mt-6">
        {hasActions ? (
          <div className="flex flex-wrap items-center gap-3">
            <RunActions
              job={job}
              onOpenDiff={onOpenDiff}
              onReview={onReview}
              onWatchPr={onWatchPr}
            />
          </div>
        ) : null}
        <RunGuidance job={job} />
      </div>
    );
  }
  return <StoppedOutcome job={job} onOpenDiff={onOpenDiff} signIn={signIn} />;
}
