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
  type ReactElement,
  type ReactNode,
} from 'react';
import { AttemptTurnFooter, shownAttemptId } from '../conversation/AttemptTurnFooter';
import { LiveAgentStatus } from '../conversation/LiveAgentStatus';
import { useUsageNote } from '../conversation/LedgerUsage';
import { EventList, EventRow, historyTurnParts } from '../conversation/ChatMessages';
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
import { TurnSection } from '../conversation/TurnSection';
import { EventsRead, useArrivals } from '../conversation/useArrivals';
import { useFooterDisclosure } from '../conversation/useFooterDisclosure';
import {
  hasEndedTranscript,
  isLiveTranscript,
  showsLiveStatus,
} from '../conversation/transcriptStatus';
import type { RunState } from '../runState';
import type { AgentEvent, AgentJob } from '../types';
import { changedFileCount } from '../workspace/workspaceGitMetadata';
import { OutgoingArrival, outgoingTurnParts, type OutgoingMessageView } from './OutgoingMessage';
import { QueueWaitNotice } from './QueueWaitNotice';
import { OutcomeCard, StoredTurnActions, offersDownload, type OutcomeSignIn } from './RunOutcome';
import type { RunRecovery } from './runRecovery';
import type { JobDetailPanels } from './useJobDetailPanels';

/**
 * Every stored turn. `contain-intrinsic-size: auto` remembers its size for when the browser skips
 * it. A skipped turn is contained, so its margins no longer merge with its neighbours': every turn
 * carries the 16px below itself, and the opening's top margin is dropped. The clip margin keeps
 * focus rings at the edges whole.
 */
const STORED_TURN_CLASS =
  '[contain-intrinsic-size:auto_1000px] [overflow-clip-margin:8px] mb-4 [&>:last-child]:mb-0 [&:not(:first-child)>:first-child]:mt-0';

/**
 * A stored turn the browser may skip laying out while it is far from the view; find in page, focus
 * and assistive technology still reach it. Not the newest one: just mounted afresh, it has no size
 * to remember, and a guess would shrink the page under a reader following the end.
 */
const SKIPPABLE_TURN_CLASS = `[content-visibility:auto] ${STORED_TURN_CLASS}`;

/** What a settled turn left: its files, and the images saved while it ran. */
function TurnResults({
  shown = true,
  job,
  outputs,
  onOpenFile,
}: {
  shown?: boolean;
  job: ComponentProps<typeof TurnDeliverables>['job'] &
    ComponentProps<typeof TurnScreenshots>['job'];
  outputs?: RecordedTurnOutputs | null;
  onOpenFile: (selection: RecordedFileSelection) => void;
}) {
  if (!shown) return null;
  return (
    <>
      <TurnDeliverables job={job} outputs={outputs} onOpenFile={onOpenFile} />
      <TurnScreenshots job={job} />
    </>
  );
}

type StoredTurnProps = Omit<
  Parameters<typeof historyTurnParts>[0],
  'results' | 'actions' | 'className'
> & {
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
};

function storedTurnParts({
  outputs,
  onOpenFile,
  threadId,
  skippable,
  workspaceChanges,
  workspaceDownload,
  onOpenDiff,
  ...props
}: StoredTurnProps) {
  const { turn } = props;
  const actions =
    hasSettledTurn(turn.state) && (workspaceChanges || workspaceDownload) ? (
      <StoredTurnActions
        jobId={turn.jobId}
        changes={workspaceChanges}
        download={workspaceDownload}
        onOpenDiff={onOpenDiff}
      />
    ) : undefined;
  return historyTurnParts({
    ...props,
    actions,
    className: skippable ? SKIPPABLE_TURN_CLASS : STORED_TURN_CLASS,
    results: (
      <TurnResults
        job={{
          id: turn.jobId,
          threadId,
          state: turn.state,
          startedAt: turn.startedAt,
          finishedAt: turn.finishedAt,
        }}
        outputs={outputs}
        onOpenFile={onOpenFile}
      />
    ),
  });
}

/**
 * One place in the transcript, keyed by its turn's number: a stored turn, or `section`, the newest
 * one's. Both are a `TurnSection` directly under this, which is what keeps a turn on the page when
 * it is stored. A stored turn is drawn again only when its own description or actions change, not
 * while the newest one streams.
 */
function TranscriptTurnView(props: StoredTurnProps | { section: ReactElement }) {
  return 'section' in props ? props.section : <TurnSection {...storedTurnParts(props)} />;
}

const TranscriptTurn = memo(TranscriptTurnView);

/** The transcript's last place: the newest turn's, or that of the message starting the next one. */
function lastPlace(
  job: AgentJob,
  newestTurn: ReactElement,
  outgoing: OutgoingMessageView | null,
  currentRewindAnchor: string | undefined,
) {
  if (!outgoing) return <TranscriptTurn key={job.turnNo} section={newestTurn} />;
  const displayNo = job.turnNo + 1;
  const rewindable =
    hasForkWorkspace(job) && (offersCurrentFork(job) || currentRewindAnchor !== undefined);
  const section = <TurnSection {...outgoingTurnParts(outgoing, { displayNo, rewindable })} />;
  return <TranscriptTurn key={displayNo} section={section} />;
}

/**
 * The shown attempt's measurements. While it runs they are a line of the turn's footer; once it
 * settles they sit above its results. The disclosure is kept here so it stays open when they move.
 */
function useMeasurements(
  job: AgentJob,
  attemptNo: number,
  selectedAttemptIsCurrent: boolean,
): { inFooter?: ReactNode; settled?: ReactNode } {
  const inProgress = selectedAttemptIsCurrent && job.state === 'running';
  const disclosure = useFooterDisclosure(
    `${job.id}:${shownAttemptId(job, attemptNo) ?? attemptNo}`,
  );
  const measurements = (
    <AttemptTurnFooter
      job={job}
      attemptNo={attemptNo}
      variant={inProgress ? 'live' : 'settled'}
      disclosure={disclosure}
    />
  );
  return inProgress ? { inFooter: measurements } : { settled: measurements };
}

/**
 * How the newest turn ends: its background commands, card and footer. While the shown attempt runs,
 * its measurements are a line of the footer (`status`); once it settles they sit above its results.
 */
function CurrentTurnEnd({
  job,
  selectedAttemptIsCurrent,
  events,
  onOpenTerminal,
  ...outcome
}: ComponentProps<typeof OutcomeCard> & {
  selectedAttemptIsCurrent: boolean;
  /** The turn's events, for the commands it left in the background. */
  events: AgentEvent[];
  onOpenTerminal: () => void;
}) {
  return (
    <>
      {selectedAttemptIsCurrent ? (
        <TurnBackgroundCommands state={job.state} events={events} onOpenTerminal={onOpenTerminal} />
      ) : null}
      <OutcomeCard job={job} {...outcome} />
    </>
  );
}

/**
 * The turns above the newest section. While a message is being sent its own section is the newest,
 * so the turn it follows is already drawn as the stored turn it is about to be.
 */
function useStoredTurns(
  job: AgentJob,
  historyTurns: ConversationTurnDescription[],
  currentTurn: ConversationTurnDescription,
  sending: boolean,
): ConversationTurnDescription[] {
  return useMemo(() => {
    if (!sending) return historyTurns;
    const { jobId, promptCard, messages } = currentTurn;
    const finished: ConversationTurnDescription = {
      ...currentTurn,
      promptCard: null,
      messages:
        promptCard === null
          ? messages
          : [{ id: 0, role: 'user', content: promptCard, jobId }, ...messages],
      isCurrent: false,
      forkable: Boolean(job.nativeForkAvailable),
      forkUnavailable: job.nativeForkUnavailable,
      startedAt: job.startedAt,
      finishedAt: job.finishedAt,
    };
    return [...historyTurns, finished];
  }, [currentTurn, historyTurns, job, sending]);
}

/**
 * The runner's note on a turn still queued or running, such as one retried after an interruption.
 * A failed or stopped turn's card says why it ended.
 */
function noteAboveActivity(job: AgentJob): string | undefined {
  return job.state === 'failed' || job.state === 'cancelled' ? undefined : ownerRunNote(job);
}

/**
 * Where the current turn's usage line goes. While the turn runs it sits below the turn, since
 * growing under a reply it would move the rows after it, such as a toggle the reader is about to
 * click.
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
 * Where the shown turn's reply would be, when it completed without one. It says to try again only
 * while the reader can answer the turn here.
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
  /** The page shows an earlier turn at its own URL. */
  laterTurn: boolean;
  recovery?: RunRecovery;
  /** A sent message whose turn the page does not show yet. */
  outgoing?: OutgoingMessageView | null;
  run: RunState;
}) {
  const t = useT();
  const { inspectTranscriptEvent, openRecordedFile, openRun, openWorkspace } = panels;
  // Stored turns are memoized, so their actions keep one identity and read the latest state through
  // this ref.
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
  const workspaceChanges = changedFileCount(job) > 0;
  const workspaceDownload = offersDownload(job);
  const threadMessages = currentTurn.messages;
  const visibleEvents = useMemo(
    () => (inPane ? currentTurn.events.filter((event) => !inPane(event)) : currentTurn.events),
    [currentTurn.events, inPane],
  );
  const selectedAttempt = job.attempts.find((attempt) => attempt.no === attemptNo);
  const runNote = noteAboveActivity(job);
  const isSuccessful = isSuccessfulState(job.state);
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
  const ended = hasEndedTranscript(job, selectedAttemptIsCurrent);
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
  const measurements = useMeasurements(job, attemptNo, selectedAttemptIsCurrent);
  const storedTurns = useStoredTurns(job, historyTurns, currentTurn, outgoing !== null);
  const newestTurn = (
    <TurnSection
      displayNo={currentTurn.displayNo}
      turnKey={currentTurn.key}
      opening={
        <>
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
                endsTurn={ended && lastVisibleMessageIndex < 0 && message.id === currentReplyId}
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
              key="prompt"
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
            on={[shownKeys.length, shownKeys.at(-1), job.state, statusShown, presentation].join(
              '|',
            )}
            enabled={read && live}
          />
        </>
      }
      activityRef={activity}
      activityLabel={t('conversationPage.activity')}
      rows={
        <EventList
          events={visibleEvents}
          presentation={presentation}
          completed={isSuccessfulState(job.state)}
          live={live}
          startedAt={job.startedAt}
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
              endsTurn={ended && index === lastVisibleMessageIndex}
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
      }
      underRows={
        <>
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
        </>
      }
      measurements={measurements.settled}
      results={
        <TurnResults
          shown={selectedAttemptIsCurrent}
          job={job}
          outputs={recordedOutputs.get(job.id)}
          onOpenFile={openRecordedFile}
        />
      }
      end={
        <>
          <CurrentTurnEnd
            job={job}
            selectedAttemptIsCurrent={selectedAttemptIsCurrent}
            status={measurements.inFooter}
            events={currentTurn.events}
            onOpenTerminal={() => openWorkspace('terminal')}
            firstRun={firstRun}
            onOpenDiff={() => openWorkspace('git')}
            onReview={onReview}
            onWatchPr={onWatchPr}
            signIn={signIn}
            laterTurn={laterTurn}
            recovery={recovery}
            onOpenRun={() => openRun(job.id, job.turnNo)}
          />
          {usage.belowTurn ? <div className="mt-2">{usage.belowTurn}</div> : null}
        </>
      }
    />
  );
  return (
    <div className="flex-1">
      {[
        ...storedTurns.map((turn, index) => {
          const rewindAnchorJobId =
            rewindAnchors[index] ?? (turn.key === job.id ? currentRewindAnchor : undefined);
          return (
            <TranscriptTurn
              key={turn.displayNo}
              turn={turn}
              skippable={index < storedTurns.length - 1}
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
        }),
        lastPlace(job, newestTurn, outgoing, currentRewindAnchor),
      ]}
      <OutgoingArrival message={outgoing} />
    </div>
  );
}
