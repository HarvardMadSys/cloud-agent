'use client';

import { useMemo, useState, type ComponentProps } from 'react';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { usePhone } from '@/lib/phoneScreen';
import { changedFileCount, knownChangeCount } from '../workspace/workspaceGitMetadata';
import { useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { Button, buttonClass } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, useLoadWhen } from '@/lib/onDemand';
import type { TranslationKey } from '@/lib/i18n/translate';
import { signInRefusal, siteMisconfiguredReason } from '../adapt/jobState';
import { ChangesIcon, OpenPageIcon } from '@/components/features/agents/messageIcons';
import {
  BackgroundCommandList,
  TurnBackgroundCommands,
  useBackgroundCommands,
} from '../conversation/TurnBackgroundCommands';
import { TurnActionRow } from '../conversation/TurnActionRow';
import {
  hasLostContext,
  isActiveJobState,
  isSuccessfulState,
  lostContextCause,
  ownerRunNote,
  workspaceStarted,
} from '../conversationJob';
import type { AgentEvent, AgentJob } from '../types';
import type { FirstRunLeft } from './FirstRunOutcome';
import type { RecoveryAction, RunRecovery } from './runRecovery';
import { RetryButton, RunRecoveryActions } from './RunRecoveryActions';
import { savedEdits, type SavedEdits } from './savedEdits';
import { SavedEditsNote } from './SavedEditsNote';
import { TurnDownloadAction } from './TurnDownloadAction';

/** Whether a turn offers the workspace's files: a chat stopped before it ran has none. */
function offersDownload(
  job: Pick<AgentJob, 'repo' | 'sandboxId' | 'diffFiles' | 'workspaceChangeCount'>,
): boolean {
  return isTemporaryWorkspace(job.repo) && workspaceStarted(job);
}

/** Its own pull request, or the workspace's latest. */
function turnPullRequestUrl(job: AgentJob): string | undefined {
  return job.prUrl ?? job.workspacePrUrl ?? job.workspacePullRequests?.[0]?.url;
}

/** What lost a chat's session, by `lostContextCause`. */
const LOST_SESSION_NOTES = {
  stop: 'outcome.lostAtStop',
  run: 'outcome.lostAtEnd',
  sandbox: 'outcome.sandboxLost',
  unknown: 'outcome.contextLost',
} as const;

function RunGuidance({
  job,
  laterTurn,
  started,
}: {
  job: AgentJob;
  laterTurn: boolean;
  /** Whether the turn is known to have run. */
  started: boolean;
}) {
  const t = useT();
  const lost = lostContextCause(job, laterTurn);
  if (lost) {
    return <p className="mt-1 text-xs text-secondary">{t(LOST_SESSION_NOTES[lost])}</p>;
  }
  // Stopped before a host took it, so there is nothing to continue from.
  if (job.state === 'cancelled' && !started) {
    return <p className="mt-1 text-xs text-secondary">{t('outcome.stoppedBeforeStart')}</p>;
  }
  if (job.state === 'failed' && job.failureCause === 'repository_too_large') {
    return <p className="mt-1 text-xs text-secondary">{t('outcome.repositoryLimit')}</p>;
  }
  return null;
}

const QUIET = { look: 'quiet' } as const;
const PANEL = { size: 'sm' } as const;

/** Outlined in the workspace's Git panel, and quiet in the row a turn ends with. */
export function ReviewButton({
  onReview,
  quiet = false,
}: {
  onReview?: () => void;
  quiet?: boolean;
}) {
  const t = useT();
  return (
    <Button
      {...(quiet ? QUIET : PANEL)}
      onClick={onReview}
      disabled={!onReview}
      title={t(onReview ? 'review.start' : 'review.unavailable')}
    >
      {t('review.tab')}
    </Button>
  );
}

export function WatchPullRequestButton({
  onWatchPr,
  quiet = false,
}: {
  onWatchPr?: () => void;
  quiet?: boolean;
}) {
  const t = useT();
  return (
    <Button
      {...(quiet ? QUIET : PANEL)}
      onClick={onWatchPr}
      held={!onWatchPr}
      title={t(onWatchPr ? 'watchPr.start' : 'watchPr.unavailable')}
    >
      {t('watchPr.action')}
    </Button>
  );
}

/** On a phone it says how much changed, since no part of the page beside it does. */
function ViewChangesButton({ count, onOpenDiff }: { count: number; onOpenDiff: () => void }) {
  const t = useT();
  const phone = usePhone();
  if (phone) {
    return (
      <Button look="quiet" onClick={onOpenDiff} className="ml-1.5 !px-0">
        <span className="rounded-full bg-surface-hover px-3 py-[7px] text-[14px] font-medium leading-5 text-foreground">
          {t(count === 1 ? 'gitPanel.files.one' : 'gitPanel.files.other', { count })}
        </span>
      </Button>
    );
  }
  return (
    <Button look="quiet" onClick={onOpenDiff}>
      <ChangesIcon />
      {t('outcome.viewChanges')}
    </Button>
  );
}

/** What the shown attempt left, by its events. */
export interface RunLeft {
  events: readonly AgentEvent[];
  onOpenTerminal: () => void;
}

const NO_EVENTS: readonly AgentEvent[] = [];

/** Whether View changes has anything to show. It reads the workspace, so the last turn's only. */
function offersChanges(job: AgentJob, laterTurn: boolean): boolean {
  return !laterTurn && changedFileCount(job) > 0;
}

/** Which card a turn that did not succeed ends with. */
function stoppedCard(job: AgentJob, signIn?: OutcomeSignIn): 'site' | 'signIn' | 'stopped' {
  if (job.failureCause === 'site_misconfigured') return 'site';
  if (job.failureCause === 'subscription_sign_in_required' && signIn) return 'signIn';
  return 'stopped';
}

/**
 * Whether the turn's card says what the run left, with View changes and Open terminal. The page
 * then leaves both out around it.
 */
function cardSaysWhatIsLeft(job: AgentJob, signIn?: OutcomeSignIn): boolean {
  return (
    !isActiveJobState(job.state) &&
    !isSuccessfulState(job.state) &&
    stoppedCard(job, signIn) === 'stopped'
  );
}

/** The footer's actions. Those on the workspace are the last turn's only. */
function runActionsOf(job: AgentJob, laterTurn: boolean, signIn?: OutcomeSignIn) {
  return {
    changes: offersChanges(job, laterTurn) && !cardSaysWhatIsLeft(job, signIn),
    download: !laterTurn && offersDownload(job),
    prUrl: turnPullRequestUrl(job),
  };
}

/**
 * The settled last turn's actions. The Git view and download read the workspace as it is now, so
 * no turn above it has them. An icon leads what
 * the turn left; a request for more work is words.
 */
function RunActions({
  job,
  onOpenDiff,
  onReview,
  onWatchPr,
  actions,
}: {
  job: AgentJob;
  onOpenDiff: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
  actions: ReturnType<typeof runActionsOf>;
}) {
  const t = useT();
  const { changes, download, prUrl } = actions;
  const prs = job.workspacePullRequests ?? [];
  return (
    <>
      {changes ? <ViewChangesButton count={changedFileCount(job)} onOpenDiff={onOpenDiff} /> : null}
      {/* A temporary workspace has no repository: its files leave as a download. */}
      {download ? <TurnDownloadAction jobId={job.id} /> : null}
      {prs.length > 1 ? (
        <>
          {prs.map((pr) => (
            <a
              key={`${pr.repo}#${pr.number}`}
              href={pr.url}
              target="_blank"
              rel="noopener noreferrer"
              className={buttonClass('quiet')}
            >
              <OpenPageIcon />
              {t('outcome.openPrFor', { repo: pr.repo, number: pr.number })}
            </a>
          ))}
          <ReviewButton onReview={onReview} quiet />
          <WatchPullRequestButton onWatchPr={onWatchPr} quiet />
        </>
      ) : prUrl ? (
        <>
          <a
            href={prUrl}
            target="_blank"
            rel="noopener noreferrer"
            className={buttonClass('quiet')}
          >
            <OpenPageIcon />
            {t('outcome.openPr')}
          </a>
          <ReviewButton onReview={onReview} quiet />
          <WatchPullRequestButton onWatchPr={onWatchPr} quiet />
        </>
      ) : null}
    </>
  );
}

// Its code comes with the first run's page, and with no other.
const FirstRunOutcome = onDemand<FirstRunLeft>(
  () => import('./FirstRunOutcome').then((module) => module.FirstRunOutcome),
  (_, waiting) => (waiting.retry ? <PartWaiting {...waiting} /> : null),
);

/** A turn the site's own setup made impossible: an alert, since only an admin can fix it. */
function SiteMisconfiguredAlert({ note }: { note: string | undefined }) {
  const t = useT();
  return (
    <Callout role="alert" className="mt-6 text-sm">
      <p className="font-medium">{t('outcome.siteMisconfigured')}</p>
      {note ? (
        <p className="mt-0.5 text-xs text-secondary [overflow-wrap:anywhere]">
          {siteMisconfiguredReason(note)}
        </p>
      ) : null}
    </Callout>
  );
}

export interface OutcomeSignIn {
  agent: string;
  account: string;
  /**
   * What becomes of the message: sent again by itself once the owner is signed in, or left for
   * them to send again, with its files when it had any.
   */
  resend: 'auto' | 'manual' | 'files';
  /** The turn is still running and goes on by itself once the owner is signed in. */
  waiting?: boolean;
  onSignIn: () => void;
}

const RESEND_NOTES = {
  auto: 'subscription.failedResends',
  manual: 'subscription.failedSendAgain',
  files: 'subscription.failedSendAgainFiles',
} as const;

/**
 * A turn whose agent is not signed in to its owner's own subscription: one that waits for it, or
 * one that ended for want of it. The button opens the
 * task's Terminal tab with the agent's own login running.
 */
function SignInRequiredCard({
  job,
  signIn,
  retry,
}: {
  job: AgentJob;
  signIn: OutcomeSignIn;
  retry?: RecoveryAction;
}) {
  const t = useT();
  const refusal = signInRefusal(job.stateNote);
  // On a task's first turn signing in is its first step, not something that went wrong.
  const starting = signIn.waiting || (job.turnNo === 1 && refusal === null);
  const failedTitle = refusal === null ? 'subscription.failedTitle' : 'subscription.refusedTitle';
  return (
    <div className="mt-6 rounded-xl border border-border bg-surface-muted px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">
            {t(starting ? 'subscription.startTitle' : failedTitle, {
              agent: signIn.agent,
              account: signIn.account,
            })}
          </p>
          {refusal !== null ? (
            <p className="mt-0.5 break-words text-xs text-secondary">
              {refusal.said}
              {refusal.mayPass ? ` ${t('subscription.refusedMayPass')}` : null}
            </p>
          ) : null}
          <p className="mt-0.5 text-xs text-secondary">
            {t(
              signIn.waiting || (starting && signIn.resend === 'auto')
                ? 'subscription.startRuns'
                : RESEND_NOTES[signIn.resend],
            )}
          </p>
        </div>
        {retry && refusal?.mayPass ? (
          <RetryButton action={retry} label="subscription.sendAgain" />
        ) : null}
        <Button look="primary" size="sm" onClick={signIn.onSignIn}>
          {t('subscription.signIn', { account: signIn.account })}
        </Button>
      </div>
    </div>
  );
}

/** The stopped card's ways to look at what is left, quieter than its ways on. */
function LookButton({ label, onClick }: { label: TranslationKey; onClick: () => void }) {
  const t = useT();
  return (
    <Button look="ghost" size="sm" onClick={onClick}>
      {t(label)}
    </Button>
  );
}

/**
 * Whether the edits a run saved can still be in the workspace. A lost session may have taken the
 * workspace along, a later turn may have changed the files, and a workspace without changes no
 * longer has any edit.
 */
function mayKeepEdits(job: AgentJob, laterTurn: boolean): boolean {
  return !laterTurn && !lostContextCause(job, laterTurn) && knownChangeCount(job) !== 0;
}

const NO_EDITS: SavedEdits = { count: 0, paths: [] };

/** What the card's line about saved edits and its View changes leave out. */
function CardAbout({
  name,
  edits,
  changes,
}: {
  name: string;
  edits: SavedEdits;
  changes: boolean;
}) {
  const t = useT();
  if (edits.count === 0 && !changes) return null;
  return (
    <About name={name}>
      {edits.count > 0 ? <p>{t('outcome.commandsMayEdit')}</p> : null}
      {changes ? <p>{t('outcome.wholeWorkspace')}</p> : null}
    </About>
  );
}

/**
 * A turn that failed or was stopped: why, what it left by its own records, and what the owner can
 * do next. It never says what was not done: nothing records that.
 */
function StoppedCard({
  job,
  laterTurn,
  recovery,
  left,
  onOpenDiff,
}: {
  job: AgentJob;
  laterTurn: boolean;
  recovery?: RunRecovery;
  left?: RunLeft;
  onOpenDiff: () => void;
}) {
  const t = useT();
  const title = t(job.state === 'failed' ? 'outcome.failed' : 'outcome.stopped');
  const runNote = ownerRunNote(job, t('runDetails.failureMissing'));
  const commands = useBackgroundCommands(job.state, left?.events ?? NO_EVENTS);
  const changes = offersChanges(job, laterTurn);
  const kept = mayKeepEdits(job, laterTurn);
  const events = left?.events;
  const edits = useMemo(() => (kept && events ? savedEdits(events) : NO_EDITS), [kept, events]);
  const terminal = commands.length > 0 ? left?.onOpenTerminal : undefined;
  // A recorded call proves that the turn ran, whatever became of its sandbox.
  const started =
    workspaceStarted(job) || Boolean(left?.events.some((event) => event.kind === 'tool_use'));
  return (
    <div className="mt-6 rounded-xl border border-border bg-surface-muted px-4 py-3 [container-type:inline-size]">
      <div className="flex items-center gap-1">
        <p className="text-sm font-medium text-foreground">{title}</p>
        <CardAbout name={title} edits={edits} changes={changes} />
      </div>
      {runNote ? (
        <p className="mt-0.5 text-xs whitespace-pre-wrap text-secondary [overflow-wrap:anywhere]">
          {runNote}
        </p>
      ) : null}
      <RunGuidance job={job} laterTurn={laterTurn} started={started} />
      <SavedEditsNote edits={edits} />
      <BackgroundCommandList job={job} commands={commands} look="part" />
      <div className="mt-3 flex flex-wrap items-center gap-2 empty:hidden">
        {recovery ? <RunRecoveryActions recovery={recovery} /> : null}
        {changes || terminal ? (
          // In a narrow card a line of their own, whose first word starts on the card's edge.
          <div className="flex flex-wrap items-center gap-2 [@container(max-width:28rem)]:-ml-3 [@container(max-width:28rem)]:basis-full">
            {changes ? <LookButton label="outcome.viewChanges" onClick={onOpenDiff} /> : null}
            {terminal ? (
              <LookButton label="backgroundCommands.openTerminal" onClick={terminal} />
            ) : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}

function OutcomeNotice({
  signIn,
  firstRun,
  watched,
  ...stopped
}: ComponentProps<typeof StoppedCard> & {
  signIn?: OutcomeSignIn;
  firstRun: boolean;
  watched: boolean;
}) {
  const t = useT();
  const { job, laterTurn } = stopped;
  if (!isSuccessfulState(job.state)) {
    const card = stoppedCard(job, signIn);
    if (card === 'site') {
      return <SiteMisconfiguredAlert note={ownerRunNote(job, t('runDetails.failureMissing'))} />;
    }
    if (card === 'signIn' && signIn) {
      return <SignInRequiredCard job={job} signIn={signIn} retry={stopped.recovery?.retry} />;
    }
    return <StoppedCard {...stopped} />;
  }
  // A pull request can be merged whatever became of the session; a reply needs it.
  if (firstRun && (job.prUrl || (!hasLostContext(job) && !job.archivedAt))) {
    return (
      <FirstRunOutcome
        pullRequest={Boolean(job.prUrl)}
        changes={offersChanges(job, laterTurn)}
        scratch={isTemporaryWorkspace(job.repo)}
        watched={watched}
      />
    );
  }
  return hasLostContext(job) ? (
    <div className="mt-4">
      <RunGuidance job={job} laterTurn={laterTurn} started />
    </div>
  ) : null;
}

/**
 * How the newest turn ends: a settled turn's card, when it has something to say, then the footer
 * every turn has.
 */
export function OutcomeCard({
  job,
  onOpenDiff,
  onReview,
  onWatchPr,
  signIn,
  firstRun = false,
  onOpenRun,
  onOpenMeasurements,
  laterTurn = false,
  recovery,
  left,
}: {
  job: AgentJob;
  onOpenDiff: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
  /** The sign-in a turn that waits for it or failed for want of it offers, when this chat can. */
  signIn?: OutcomeSignIn;
  firstRun?: boolean;
  onOpenRun?: () => void;
  onOpenMeasurements?: (jobId: string, turnNo: number) => void;
  /** A later turn exists, which the page is about to show; the workspace's actions are its. */
  laterTurn?: boolean;
  recovery?: RunRecovery;
  /** Absent while the page shows another attempt than the turn's last. */
  left?: RunLeft;
}) {
  useLoadWhen(firstRun, FirstRunOutcome);
  const settled = !isActiveJobState(job.state);
  const [watched] = useState(!settled);
  const actions = runActionsOf(job, laterTurn, signIn);
  // A turn that stopped or failed still links its pull request, with both offers disabled.
  const successful = isSuccessfulState(job.state);
  return (
    <>
      {left && !cardSaysWhatIsLeft(job, signIn) ? (
        <TurnBackgroundCommands job={job} {...left} />
      ) : null}
      {settled ? (
        <OutcomeNotice
          job={job}
          signIn={signIn}
          firstRun={firstRun}
          watched={watched}
          laterTurn={laterTurn}
          recovery={recovery}
          left={left}
          onOpenDiff={onOpenDiff}
        />
      ) : signIn?.waiting ? (
        <SignInRequiredCard job={job} signIn={signIn} />
      ) : null}
      <TurnActionRow
        jobId={job.id}
        actions={
          settled && Object.values(actions).some(Boolean) ? (
            <RunActions
              job={job}
              onOpenDiff={onOpenDiff}
              onReview={successful ? onReview : undefined}
              onWatchPr={successful ? onWatchPr : undefined}
              actions={actions}
            />
          ) : undefined
        }
        onOpenRun={onOpenRun}
        onOpenMeasurements={
          onOpenMeasurements ? () => onOpenMeasurements(job.id, job.turnNo) : undefined
        }
      />
    </>
  );
}
