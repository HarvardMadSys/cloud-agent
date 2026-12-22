'use client';

import { useT } from '@/components/providers';
import { GlideOnChange } from '@/lib/glide';
import {
  memo,
  useCallback,
  useContext,
  useMemo,
  useRef,
  type ComponentProps,
  type ReactNode,
} from 'react';
import { AttemptTurnFooter } from '../conversation/AttemptTurnFooter';
import { LiveAgentStatus } from '../conversation/LiveAgentStatus';
import { useUsageNote } from '../conversation/LedgerUsage';
import { EventList, EventRow, HistoryTurn } from '../conversation/ChatMessages';
import { UserMessage } from '../conversation/MessageBubbles';
import { NoReplyNotice } from '../conversation/NoReplyNotice';
import { ThreadTurn } from '../conversation/ThreadTurn';
import { endedWithoutReply } from '../conversation/turnReply';
import { hasLostContext, isSuccessfulState, ownerRunNote } from '../conversationJob';
import { hasForkWorkspace, offersCurrentFork, offersFork } from '../fork/forkAvailability';
import {
  eventBlockKey,
  messageBlockKey,
  type ConversationTurnDescription,
} from '../conversation/conversationTurnNavigation';
import {
  hasSettledTurn,
  type RecordedFileSelection,
  type RecordedTurnOutputs,
} from '../conversation/recordedTurnOutputs';
import type { TranscriptPresentation } from '../conversation/transcriptPresentation';
import { TurnBackgroundCommands } from '../conversation/TurnBackgroundCommands';
import { filesSentWith } from '../conversation/SentAttachments';
import { TurnDeliverables } from '../conversation/TurnDeliverables';
import { TurnScreenshots } from '../conversation/TurnScreenshots';
import { EventsRead, useArrivals } from '../conversation/useArrivals';
import { useFooterDisclosure } from '../conversation/useFooterDisclosure';
import { isLiveTranscript, showsLiveStatus } from '../conversation/transcriptStatus';
import type { RunState } from '../runState';
import type { AgentEvent, AgentJob } from '../types';
import { OutgoingMessage, type OutgoingMessageView } from './OutgoingMessage';
import { QueueWaitNotice } from './QueueWaitNotice';
import { OutcomeCard, StoredTurnActions, offersDownload, type OutcomeSignIn } from './RunOutcome';
import type { RunRecovery } from './runRecovery';
import type { JobDetailPanels } from './useJobDetailPanels';

/**
 * Every stored turn. Its size is remembered whenever it is laid out
 * (`contain-intrinsic-size: auto`), for when the browser skips it (below).
 *
 * A turn the browser may skip is contained, which keeps its children's margins
 * from merging with the neighbouring turns'. So every turn carries the 16px
 * below itself (its footer's), and the opening's own top margin is dropped,
 * since it only ever merged into that gap. The first turn keeps its opening's
 * margin, which had no neighbour to merge with. Every row sits where it did,
 * contained or not. The clip margin keeps focus rings at a contained turn's
 * edges whole.
 */
const STORED_TURN_CLASS =
  '[contain-intrinsic-size:auto_1000px] [overflow-clip-margin:8px] mb-4 [&>:last-child]:mb-0 [&:not(:first-child)>:first-child]:mt-0';

/**
 * A stored turn the browser may skip laying out while it is far from the view.
 * It then holds the size it last had, or a guess before it was first laid out.
 * Find in page, focus and assistive technology still reach it;
 * `useConversationScroll` holds the reader still while it takes its real size.
 *
 * Not the newest stored turn. A moment ago that was the live turn, now mounted
 * afresh with no size to remember: a guess would shrink the page under a reader
 * following the end, for the frame before the browser lays it out. It can also
 * still be running behind a queued turn. It is laid out until a newer turn
 * arrives, by which time its size is remembered.
 */
const SKIPPABLE_TURN_CLASS = `[content-visibility:auto] ${STORED_TURN_CLASS}`;

/** A stored turn of the transcript, with the results it recorded. */
function StoredTurnView({
  outputs,
  onOpenFile,
  threadId,
  skippable,
  workspaceChanges,
  workspaceDownload,
  onOpenDiff,
  ...props
}: Omit<ComponentProps<typeof HistoryTurn>, 'results' | 'actions' | 'className'> & {
  outputs?: RecordedTurnOutputs | null;
  onOpenFile: (selection: RecordedFileSelection) => void;
  /** The conversation, so every turn shares one listing of its images. */
  threadId: string;
  /** Whether the browser may skip laying it out (see `SKIPPABLE_TURN_CLASS`). */
  skippable: boolean;
  /** Whether the conversation's workspace has changes for the Git view to show. */
  workspaceChanges: boolean;
  /** Whether its files can be downloaded. */
  workspaceDownload: boolean;
  onOpenDiff: () => void;
}) {
  const { turn } = props;
  // A settled turn keeps the workspace actions it offered as the newest turn,
  // in the same footer; they read the workspace as it is now.
  const actions =
    hasSettledTurn(turn.state) && (workspaceChanges || workspaceDownload) ? (
      <StoredTurnActions
        jobId={turn.jobId}
        changes={workspaceChanges}
        download={workspaceDownload}
        onOpenDiff={onOpenDiff}
      />
    ) : undefined;
  return (
    <HistoryTurn
      {...props}
      actions={actions}
      className={skippable ? SKIPPABLE_TURN_CLASS : STORED_TURN_CLASS}
      results={
        <>
          <TurnDeliverables
            job={{ id: turn.jobId, state: turn.state }}
            outputs={outputs}
            onOpenFile={onOpenFile}
          />
          <TurnScreenshots
            job={{
              id: turn.jobId,
              threadId,
              state: turn.state,
              startedAt: turn.startedAt,
              finishedAt: turn.finishedAt,
            }}
          />
        </>
      }
    />
  );
}

// A stored turn does not change while the current one streams or the owner
// types, so it is drawn again only when its own description or actions do.
const StoredTurn = memo(StoredTurnView);

/**
 * How the newest turn ends: its measurements, the results it recorded, its
 * card and the footer every turn has. While the shown attempt runs, its
 * measurements are a line of the footer, where its actions will be; once it
 * settles they sit above its results. The header's status pill and the
 * transcript's status line say what state the run is in. What the reader
 * opened in the measurements is kept here, so it stays open when they move.
 */
function CurrentTurnEnd({
  job,
  attemptNo,
  selectedAttemptIsCurrent,
  outputs,
  onOpenFile,
  events,
  onOpenTerminal,
  ...outcome
}: Omit<ComponentProps<typeof OutcomeCard>, 'status'> & {
  attemptNo: number;
  selectedAttemptIsCurrent: boolean;
  outputs?: RecordedTurnOutputs | null;
  onOpenFile: (selection: RecordedFileSelection) => void;
  /** The turn's events, for the commands it left in the background. */
  events: AgentEvent[];
  onOpenTerminal: () => void;
}) {
  const inProgress = selectedAttemptIsCurrent && job.state === 'running';
  const disclosure = useFooterDisclosure(`${job.id}:${attemptNo}`);
  const measurements = (
    <AttemptTurnFooter
      job={job}
      attemptNo={attemptNo}
      variant={inProgress ? 'live' : 'settled'}
      disclosure={disclosure}
    />
  );
  return (
    <>
      {inProgress ? null : measurements}
      {selectedAttemptIsCurrent ? (
        <>
          <TurnDeliverables job={job} outputs={outputs} onOpenFile={onOpenFile} />
          <TurnScreenshots job={job} />
          <TurnBackgroundCommands
            state={job.state}
            events={events}
            onOpenTerminal={onOpenTerminal}
          />
        </>
      ) : null}
      <OutcomeCard job={job} {...outcome} status={inProgress ? measurements : undefined} />
    </>
  );
}

/**
 * The runner's note on a turn that is still queued or running, such as one
 * retried after an interruption. A failed or stopped turn's card says why it
 * ended (`OutcomeCard`); said above its activity too, the reason read twice.
 */
function noteAboveActivity(job: AgentJob): string | undefined {
  return job.state === 'failed' || job.state === 'cancelled' ? undefined : ownerRunNote(job);
}

/**
 * Where the current turn's usage line goes: in Chat, the note that a provided
 * model ran the turn (its tokens are in the Context tab). Once the turn has
 * settled it sits under the turn's last reply. While the turn runs its usage
 * arrives and changes as the reader follows the turn's end, so it sits below
 * the turn instead: under a reply it moved the rows added after it, such as a
 * call's toggle the reader was about to click. A turn with no reply also has
 * it below.
 */
function placeUsage(
  usageFooter: ReactNode,
  live: boolean,
  hasReply: boolean,
): { underReply?: ReactNode; belowTurn?: ReactNode } {
  if (!usageFooter) return {};
  return live || !hasReply ? { belowTurn: usageFooter } : { underReply: usageFooter };
}

/**
 * Where the shown turn's reply would be, when it completed without one
 * (`endedWithoutReply`, which reads the turn's own pull request, not the
 * conversation's `job.prUrl`). An earlier attempt's rows are not what the
 * turn ended with. It says to try again while the reader can answer the turn
 * here: not when its session is lost (its card says to start a new task), the
 * task is archived, or the page shows an earlier turn of a conversation that
 * has gone on.
 */
function CurrentTurnNoReply({
  job,
  turn,
  selectedAttemptIsCurrent,
  laterTurn,
}: {
  job: AgentJob;
  turn: ConversationTurnDescription;
  selectedAttemptIsCurrent: boolean;
  laterTurn: boolean;
}) {
  if (!selectedAttemptIsCurrent || !endedWithoutReply(turn)) return null;
  return <NoReplyNotice followUp={!hasLostContext(job) && !job.archivedAt && !laterTurn} />;
}

/** Renders conversation turns; navigation and mutations remain with the page. */
export function JobTranscript({
  panels,
  job,
  historyTurns,
  currentTurn,
  presentation,
  hasStoredEvents,
  rewindAnchors,
  currentRewindAnchor,
  forking,
  forkFrom,
  attemptNo,
  liveAttempt,
  onSelectAttempt,
  selectedAttemptIsCurrent,
  firstRun,
  recordedOutputs,
  onReview,
  onWatchPr,
  signIn,
  inPane,
  laterTurn,
  recovery,
  outgoing = null,
  run,
}: {
  panels: JobDetailPanels;
  job: AgentJob;
  historyTurns: ConversationTurnDescription[];
  currentTurn: ConversationTurnDescription;
  presentation: TranscriptPresentation;
  hasStoredEvents: boolean;
  rewindAnchors: (string | undefined)[];
  currentRewindAnchor?: string;
  forking: boolean;
  forkFrom: (anchorJobId: string, draft?: string) => void;
  attemptNo: number;
  liveAttempt: number;
  onSelectAttempt: (attemptNo: number) => void;
  selectedAttemptIsCurrent: boolean;
  firstRun: boolean;
  recordedOutputs: Map<string, RecordedTurnOutputs | null>;
  onReview?: () => void;
  onWatchPr?: () => void;
  /** The sign-in the shown turn offers, when it failed for want of one. */
  signIn?: OutcomeSignIn;
  /** The shown turn's rows the subagent pane shows instead, while it is open. */
  inPane?: (event: AgentEvent) => boolean;
  /** The page shows an earlier turn at its own URL: the conversation has a later one. */
  laterTurn: boolean;
  /** What the shown turn's card offers when it stopped or failed (`runRecovery`). */
  recovery?: RunRecovery;
  /** A sent message whose turn the page does not show yet, drawn where that turn will start. */
  outgoing?: OutgoingMessageView | null;
  /** Where the run stands (`runState`), which the status line at the transcript's end says. */
  run: RunState;
}) {
  const t = useT();
  const { inspectTranscriptEvent, openRecordedFile, openRun, openWorkspace } = panels;
  // Stored turns are memoized, so their actions keep one identity and reach
  // the latest state through this ref instead of changing with every render.
  const storedTurnActions = useRef({
    forkFrom,
    inspectTranscriptEvent,
    openRecordedFile,
    openWorkspace,
  });
  storedTurnActions.current = { forkFrom, inspectTranscriptEvent, openRecordedFile, openWorkspace };
  const forkStoredTurn = useCallback(
    (anchorJobId: string) => void storedTurnActions.current.forkFrom(anchorJobId),
    [],
  );
  const rewindStoredTurn = useCallback(
    (anchorJobId: string, prompt: string) =>
      void storedTurnActions.current.forkFrom(anchorJobId, prompt),
    [],
  );
  const inspectStoredEvent = useCallback(
    (event: AgentEvent, eventJobId: string) =>
      storedTurnActions.current.inspectTranscriptEvent(event, eventJobId),
    [],
  );
  const openStoredFile = useCallback(
    (selection: RecordedFileSelection) => storedTurnActions.current.openRecordedFile(selection),
    [],
  );
  const openStoredDiff = useCallback(() => storedTurnActions.current.openWorkspace('git'), []);
  const workspaceChanges = job.diffFiles.length > 0;
  const workspaceDownload = offersDownload(job);
  const threadMessages = currentTurn.messages;
  const visibleEvents = useMemo(
    () => (inPane ? currentTurn.events.filter((event) => !inPane(event)) : currentTurn.events),
    [currentTurn.events, inPane],
  );
  const selectedAttempt = job.attempts.find((attempt) => attempt.no === attemptNo);
  const runNote = noteAboveActivity(job);
  const isSuccessful = isSuccessfulState(job.state);
  // Where a message offers Fork from here or Edit & rewind. A control that
  // cannot fork yet stays, unavailable, and says why (`messageForkBlocked`).
  const forkWorkspace = hasForkWorkspace(job);
  const forkCurrent = offersCurrentFork(job);
  const currentReplyId = [...threadMessages]
    .reverse()
    .find((message) => message.role === 'assistant' && message.jobId === job.id)?.id;
  const lastThreadAssistantMessageId = [...threadMessages]
    .reverse()
    .find((message) => message.role === 'assistant')?.id;
  const lastVisibleMessageIndex = visibleEvents.reduce(
    (last, event, index) => (event.kind === 'message' ? index : last),
    -1,
  );
  const live = isLiveTranscript(job, selectedAttemptIsCurrent);
  const statusShown = showsLiveStatus(live, visibleEvents, presentation);
  // What the running turn adds fades in (`useArrivals`). The rows the
  // subagent pane shows for now are known, so closing it fades nothing.
  const activity = useRef<HTMLDivElement>(null);
  const shownKeys = useMemo(
    () => visibleEvents.map((event, index) => eventBlockKey(job.id, event, index)),
    [visibleEvents, job.id],
  );
  const turnKeys = useMemo(
    () => currentTurn.events.map((event, index) => eventBlockKey(job.id, event, index)),
    [currentTurn.events, job.id],
  );
  useArrivals(activity, shownKeys, turnKeys, live);
  const read = useContext(EventsRead);
  const usageNote = useUsageNote(selectedAttemptIsCurrent);
  const usage = placeUsage(
    usageNote,
    live,
    lastVisibleMessageIndex >= 0 || currentReplyId !== undefined,
  );
  return (
    <div className="flex-1">
      {historyTurns.map((turn, index) => {
        const rewindAnchorJobId = rewindAnchors[index];
        return (
          <StoredTurn
            key={turn.key}
            turn={turn}
            skippable={index < historyTurns.length - 1}
            presentation={presentation}
            onInspectEvent={hasStoredEvents ? inspectStoredEvent : undefined}
            outputs={recordedOutputs.get(turn.jobId)}
            onOpenFile={openStoredFile}
            threadId={job.threadId}
            showActivityDetails={false}
            rewindAnchorJobId={rewindAnchorJobId}
            busy={forking}
            onFork={forkWorkspace && offersFork(turn) ? forkStoredTurn : undefined}
            onRewind={rewindAnchorJobId && forkWorkspace ? rewindStoredTurn : undefined}
            onOpenRun={openRun}
            workspaceChanges={workspaceChanges}
            workspaceDownload={workspaceDownload}
            onOpenDiff={openStoredDiff}
          />
        );
      })}
      <section aria-label={`Run ${currentTurn.displayNo}`} data-turn-key={currentTurn.key}>
        {threadMessages.map((message) => {
          // Only a prompt starts a turn a rewind could replace.
          const rewindAnchor =
            message.role === 'user' && !message.midTurn && currentRewindAnchor !== message.jobId
              ? currentRewindAnchor
              : undefined;
          return (
            <ThreadTurn
              key={message.id}
              message={message}
              goalTurn={currentTurn.goalTurn}
              attachments={filesSentWith(currentTurn, message)}
              blockKey={messageBlockKey(message.jobId, message.id)}
              footer={
                lastVisibleMessageIndex < 0 && message.id === currentReplyId
                  ? usage.underReply
                  : undefined
              }
              busy={forking}
              onFork={
                message.role === 'assistant' &&
                message.id === lastThreadAssistantMessageId &&
                isSuccessful &&
                forkCurrent
                  ? () => void forkFrom(message.jobId)
                  : undefined
              }
              onRewind={
                rewindAnchor && forkWorkspace
                  ? (content) => void forkFrom(rewindAnchor, content ?? message.content)
                  : undefined
              }
            />
          );
        })}

        {job.historyIncludesPrompt ? null : (
          <UserMessage
            text={job.prompt || job.title}
            blockKey={`${job.id}:prompt`}
            attachments={job.attachments}
            busy={forking}
            onRewind={
              currentRewindAnchor && forkWorkspace
                ? () => void forkFrom(currentRewindAnchor, job.prompt || job.title)
                : undefined
            }
          />
        )}

        {runNote ? <p className="mb-2 text-xs text-secondary">{runNote}</p> : null}

        {job.attempts.length > 1 ? (
          <details
            className="my-3 text-xs"
            onToggle={(event) => {
              if (!event.currentTarget.open) {
                onSelectAttempt(liveAttempt);
              }
            }}
          >
            <summary className="cursor-pointer text-secondary">
              {t('conversation.executionHistory', { count: job.attempts.length })}
              {attemptNo !== liveAttempt
                ? ` · ${t('conversation.viewingExecution', { number: attemptNo })}`
                : ''}
            </summary>
            <p className="mt-2 text-secondary">{t('conversation.executionHistoryHint')}</p>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              {job.attempts.map((attempt) => (
                <button
                  key={attempt.no}
                  type="button"
                  aria-pressed={attempt.no === attemptNo}
                  onClick={() => {
                    onSelectAttempt(attempt.no);
                  }}
                  className={`rounded-md px-2 py-1 ${
                    attempt.no === attemptNo
                      ? 'bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-900'
                      : 'bg-gray-100 dark:bg-white/5 text-secondary hover:bg-gray-200 dark:hover:bg-white/15'
                  }`}
                >
                  {attempt.no} · {attempt.status}
                </button>
              ))}
            </div>
          </details>
        ) : null}

        {selectedAttempt?.status === 'superseded' && selectedAttempt.note ? (
          <div className="my-3 rounded-lg border border-amber-200 dark:border-amber-500/25 bg-amber-50 dark:bg-amber-500/10 px-3 py-2 text-[13px] text-amber-800 dark:text-amber-300">
            {selectedAttempt.note}
          </div>
        ) : null}

        {/* Rows make room for what the run adds, and close over the steps that
            fold when it ends. */}
        <GlideOnChange
          target={activity}
          scope={`${job.id}:${attemptNo}`}
          on={[shownKeys.length, shownKeys.at(-1), job.state, statusShown, presentation].join('|')}
          enabled={read && live}
        />
        <div ref={activity} aria-label={t('conversationPage.activity')} className="mt-2">
          <EventList
            events={visibleEvents}
            presentation={presentation}
            completed={isSuccessfulState(job.state)}
            live={live}
            firstRun={firstRun}
            onInspectEvent={hasStoredEvents ? inspectTranscriptEvent : undefined}
            showActivityDetails={false}
            jobId={job.id}
            renderEvent={(event, index, blockKey) => (
              <EventRow
                event={event}
                presentation={presentation}
                jobId={job.id}
                onInspectEvent={hasStoredEvents ? inspectTranscriptEvent : undefined}
                blockKey={blockKey}
                busy={forking}
                firstRun={firstRun}
                footer={index === lastVisibleMessageIndex ? usage.underReply : undefined}
                onFork={
                  event.kind === 'message' &&
                  index === lastVisibleMessageIndex &&
                  isSuccessful &&
                  forkCurrent &&
                  selectedAttemptIsCurrent
                    ? () => void forkFrom(job.id)
                    : undefined
                }
              />
            )}
          />
          {/* What the agent is doing now, where its next output will appear. */}
          <LiveAgentStatus job={job} run={run} inline hidden={!statusShown} />
          <CurrentTurnNoReply
            job={job}
            turn={currentTurn}
            selectedAttemptIsCurrent={selectedAttemptIsCurrent}
            laterTurn={laterTurn}
          />
          <QueueWaitNotice
            jobId={job.id}
            waiting={job.state === 'queued' && visibleEvents.length === 0}
          />
        </div>

        <CurrentTurnEnd
          job={job}
          attemptNo={attemptNo}
          selectedAttemptIsCurrent={selectedAttemptIsCurrent}
          outputs={recordedOutputs.get(job.id)}
          onOpenFile={openRecordedFile}
          events={currentTurn.events}
          onOpenTerminal={() => openWorkspace('terminal')}
          firstRun={firstRun}
          onOpenDiff={() => openWorkspace('git')}
          onReview={onReview}
          onWatchPr={onWatchPr}
          signIn={signIn}
          laterTurn={laterTurn}
          recovery={recovery}
          // The inspector's Run details open on the turn the reader is
          // looking at, which is this one.
          onOpenRun={() => openRun(job.id, job.turnNo)}
        />
        {usage.belowTurn ? <div className="mt-2">{usage.belowTurn}</div> : null}
      </section>
      <OutgoingMessage message={outgoing} />
    </div>
  );
}
