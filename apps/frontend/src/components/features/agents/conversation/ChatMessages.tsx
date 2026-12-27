'use client';

import { DISCLOSURE_SUMMARY, DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { memo, useLayoutEffect, useMemo, useRef, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { ThreadTurn } from './ThreadTurn';
import { EMPTY_TOOL_OUTPUT } from '../adapt/events';
import { messageBlockKey, type ConversationTurnDescription } from './conversationTurnNavigation';
import { isActiveJobState, isSuccessfulState } from '../conversationJob';
import type { RunState } from '../runState';
import type { AgentEvent, AgentJob } from '../types';
import { LiveAgentStatus, liveStatusOf, type LiveStatus } from './LiveAgentStatus';
import { AssistantMessage, UserMessage } from './MessageBubbles';
import { ForkIcon } from './messageIcons';
import { ForkActionButton } from '../fork/ForkActionButton';
import { GoalReportNote } from '../goal/GoalRoundNote';
import type { TranscriptPresentation } from './transcriptPresentation';
import { LifecycleRow, ModelRetryRow, OverlaidAnchors, SandboxSetupRow } from './StatusRows';
import { filesSentWith } from './SentAttachments';
import { chatBlocks, chatRows, groupedRows, rowsBeforeFold, standardRows } from './steps/chatRows';
import { backgroundCaller, callingGroup, drawsLiveCall, liveSpeaker } from './steps/liveSpeaker';
import { useKeptRows, useRowDisclosure } from './steps/rowDisclosure';
import { ReasoningLine } from './steps/ReasoningLine';
import { hasGround, StepGroup } from './steps/StepGroup';
import { StepRow } from './steps/StepRow';
import { SubagentStep } from './steps/SubagentStep';
import type {
  ChatBlock,
  ChatRow,
  EventChatRow,
  InspectEvent,
  WorkStretchBlock,
} from './steps/types';
import { WorkStretch, stretchAnchors, type LostFocus } from './steps/WorkStretch';
import { TurnActionRow } from './TurnActionRow';
import { TurnPrompt } from './TurnPrompt';
import { TurnSection, type TurnParts } from './TurnSection';
import { NoReplyNotice } from './NoReplyNotice';
import { endedWithoutReply } from './turnReply';
import { useSteerStep } from '../job-detail/conversationMetrics';
import { SteerBadge } from '../trajectory/SteerBadge';

/** The job of the running turn. Without `run`, its status is only what the live note says. */
export interface RunningTurn {
  job: AgentJob;
  run?: RunState;
}

type RenderEvent = (event: AgentEvent, index: number, blockKey: string) => ReactNode;

/**
 * A message or a note about the run. The box stands even without anchors to hold, so a message is
 * not drawn anew when a call that draws nothing leaves it one.
 */
function EventBlock({
  row,
  retrying,
  lostFocus,
  renderEvent,
}: {
  row: EventChatRow;
  /** The request it names is still being tried again. */
  retrying: boolean;
  /** Told the row's anchor when it goes with the focus in it. */
  lostFocus: LostFocus;
  renderEvent: RenderEvent;
}) {
  const { event, index, anchors } = row;
  const [blockKey, ...others] = anchors;
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const drawn = box.current;
    return () => {
      // Run before the row leaves the page, while it still has the focus.
      if (drawn?.contains(document.activeElement)) lostFocus.current = blockKey;
    };
  }, [lostFocus, blockKey]);
  return (
    <div ref={box} className="relative">
      <OverlaidAnchors anchors={others} />
      {event.kind === 'model_retry' ? (
        <ModelRetryRow event={event} blockKey={blockKey} live={retrying} />
      ) : (
        renderEvent(event, index, blockKey)
      )}
    </div>
  );
}

/** A stretch with nothing to say, such as a ready setup: only the reading places in it. */
function WordlessStretch({ stretch }: { stretch: WorkStretchBlock }) {
  return (
    <div className="relative">
      <OverlaidAnchors anchors={stretchAnchors(stretch)} />
    </div>
  );
}

interface EventListProps {
  events: AgentEvent[];
  jobId: string;
  /** The place in `events` of the message an ended agent finished with. */
  finalMessage?: number;
  /** Draws a message, or a note about the run. Calls, reasoning and setup draw themselves. */
  renderEvent?: RenderEvent;
  presentation?: TranscriptPresentation;
  /** The turn ended as it should. */
  completed?: boolean;
  /** The turn is running and shows its live attempt. */
  live?: boolean;
  /** The live turn's job, for the list to say what its agent does now. */
  running?: RunningTurn;
  /** What it does now, for a subagent's list, which reads nothing out. */
  now?: LiveStatus | null;
  /** When the turn's newest run started, as its row says. */
  startedAt?: string | null;
  /** The first turn of the owner's first conversation: milestones say what they mean. */
  firstRun?: boolean;
  onInspectEvent?: InspectEvent;
}

/**
 * What the agent did, as one level draws it. While it runs, what it does now is said once: by the
 * running call's row, by Compact's line, or by a line at the end.
 */
export function EventList({
  events,
  jobId,
  presentation = 'standard',
  completed = false,
  live = false,
  running,
  now = null,
  startedAt,
  firstRun = false,
  onInspectEvent,
  finalMessage = -1,
  renderEvent = (event, index, blockKey) => (
    <EventRow {...{ event, blockKey, firstRun }} endsTurn={index === finalMessage} />
  ),
}: EventListProps) {
  const blocks = useMemo(() => {
    const options = { jobId, live, completed };
    return chatBlocks(chatRows(events, options), presentation, options);
  }, [events, jobId, live, completed, presentation]);
  const status = live && running ? liveStatusOf(running.job, running.run) : now;
  const background = backgroundCaller(blocks, status?.tool);
  const { open } = useRowDisclosure(background?.key ?? '', presentation === 'detailed');
  const calling = callingGroup(blocks, status?.tool);
  const { open: unfolded } = useRowDisclosure(calling?.key ?? '', false);
  const folds = presentation === 'standard';
  const kept = useKeptRows();
  const silent = [
    ...(background && !open ? [background] : []),
    ...(calling && folds && !unfolded ? calling.rows.slice(rowsBeforeFold(calling, kept)) : []),
  ];
  const speaker = live ? liveSpeaker(blocks, status?.tool, silent) : undefined;
  const last = blocks.at(-1);
  const lostFocus = useRef<string | null>(null);
  // After the lines, which take the focus of what folds into them in this same draw or not at all.
  useLayoutEffect(() => {
    lostFocus.current = null;
  });

  const drawRow = (row: ChatRow): ReactNode => {
    if (row.kind === 'event') {
      return (
        <EventBlock
          key={row.key}
          row={row}
          retrying={live && row.newest === true}
          lostFocus={lostFocus}
          renderEvent={renderEvent}
        />
      );
    }
    if (row.kind === 'reasoning') return <ReasoningLine key={row.key} row={row} />;
    if (row.kind === 'setup') {
      const { phases, state, anchors } = row;
      return (
        <SandboxSetupRow
          key={row.key}
          {...{ phases, state, anchors, jobId, startedAt, firstRun }}
        />
      );
    }
    const step = {
      openByDefault: presentation === 'detailed',
      jobId,
      onInspectEvent,
      liveTool: drawsLiveCall(row, status?.tool) ? status?.tool : undefined,
    };
    return row.kind === 'subagent' ? (
      <SubagentStep key={row.key} row={row} {...step} />
    ) : (
      <StepRow key={row.key} row={row} {...step} />
    );
  };
  const drawBlock = (block: ChatBlock): ReactNode => {
    if (block.kind === 'row') return drawRow(block.row);
    if (block.kind === 'stretch') return drawStretch(block);
    return (
      <StepGroup key={block.key} group={block} folds={folds}>
        {drawRow}
      </StepGroup>
    );
  };
  const drawStretch = (stretch: WorkStretchBlock): ReactNode => {
    const said = stretch === speaker ? status : null;
    if (!said && !stretch.steps && !stretch.notes) {
      return <WordlessStretch key={stretch.key} stretch={stretch} />;
    }
    return (
      <WorkStretch key={stretch.key} {...{ stretch, completed, lostFocus }} status={said}>
        {() => groupedRows(standardRows(stretch.rows)).map(drawBlock)}
      </WorkStretch>
    );
  };
  return (
    <>
      {blocks.map(drawBlock)}
      {live && running ? (
        <LiveAgentStatus
          {...running}
          inline
          hidden={speaker?.kind === 'row' && speaker.row.kind === 'event'}
          elsewhere={speaker !== undefined}
          grounded={last?.kind === 'group' && hasGround(last)}
        />
      ) : null}
    </>
  );
}

/** A message sent into the running turn, marked with the step it arrived during. */
function SteerMessage({
  event,
  blockKey,
}: {
  event: Extract<AgentEvent, { kind: 'user_message' }>;
  blockKey?: string;
}) {
  const duringStep = useSteerStep(event.sourceEventId);
  return (
    <UserMessage
      text={event.text}
      blockKey={blockKey}
      badge={
        <SteerBadge
          steer={{ duringStep: duringStep ?? null }}
          pending={duringStep === undefined}
          inChat
        />
      }
    />
  );
}

/** The word after a result no call could take; only a failed one says so in red. */
function unmatchedOutcome(
  event: Extract<AgentEvent, { kind: 'tool_result' }>,
  t: ReturnType<typeof useT>,
): string {
  if (event.cancelled) return ` · ${t('transcript.callCancelled')}`;
  if (event.skipped) return ` · ${t('transcript.callSkipped')}`;
  return event.isError ? ` · ${t('transcript.callFailed')}` : '';
}

function EventRowView({
  event,
  onFork,
  busy,
  footer,
  endsTurn,
  blockKey,
  firstRun,
}: {
  event: AgentEvent;
  onFork?: () => void;
  busy?: boolean;
  footer?: ReactNode;
  /** The message an ended turn finished with (`AssistantMessage`). */
  endsTurn?: boolean;
  /** Stable row identity, so a layout change never moves a reader off it. */
  blockKey?: string;
  firstRun?: boolean;
}) {
  const t = useT();
  if (event.kind === 'lifecycle')
    return (
      <LifecycleRow
        text={event.text}
        message={event.message}
        blockKey={blockKey}
        firstRun={firstRun}
      />
    );
  if (event.kind === 'message') {
    return (
      <AssistantMessage
        text={event.text}
        report={event.report && <GoalReportNote report={event.report} />}
        streaming={event.streaming}
        footer={footer}
        endsTurn={endsTurn}
        blockKey={blockKey}
        extraActions={
          onFork ? (
            <ForkActionButton
              label={t('transcript.forkHere')}
              icon={<ForkIcon />}
              busy={busy}
              onClick={onFork}
            />
          ) : undefined
        }
      />
    );
  }
  if (event.kind === 'user_message') return <SteerMessage event={event} blockKey={blockKey} />;
  if (event.kind === 'tool_result') {
    return (
      <details
        data-block-key={blockKey}
        className="my-1 rounded-lg border border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900"
      >
        <summary
          className={`${DISCLOSURE_SUMMARY} px-3 py-2 text-[13px] ${event.isError && !event.cancelled ? 'text-rose-600 dark:text-rose-400' : 'text-secondary'}`}
        >
          <DisclosureChevron />
          {t('transcript.unmatchedResult')}
          {unmatchedOutcome(event, t)}
        </summary>
        <pre className="m-3 max-h-72 overflow-auto whitespace-pre-wrap rounded-md bg-gray-950 px-3 py-2.5 font-mono text-xs text-gray-200">
          {event.text || EMPTY_TOOL_OUTPUT}
        </pre>
      </details>
    );
  }
  return null;
}

/**
 * A message, a milestone, or a result no call took. A running turn draws its list for every
 * streamed event, and most of its rows are as they were.
 */
export const EventRow = memo(EventRowView);

interface HistoryTurnProps {
  turn: ConversationTurnDescription;
  rewindAnchorJobId?: string;
  busy: boolean;
  onFork?: (jobId: string) => void;
  onRewind?: (jobId: string, prompt: string) => void;
  onOpenRun?: (jobId: string, turnNo: number) => void;
  onOpenMeasurements?: (jobId: string, turnNo: number) => void;
  presentation?: TranscriptPresentation;
  onInspectEvent?: InspectEvent;
  results?: ReactNode;
  className?: string;
  live?: boolean;
  running?: RunningTurn;
  /** When the turn's newest run started: the newest turn's own job says it. */
  startedAt?: string | null;
}

export function HistoryTurn(props: HistoryTurnProps) {
  return <TurnSection {...historyTurnParts(props)} />;
}

export function historyTurnParts({
  turn,
  rewindAnchorJobId,
  busy,
  onFork,
  onRewind,
  onOpenRun,
  onOpenMeasurements,
  presentation,
  onInspectEvent,
  results,
  className,
  live = false,
  running,
  startedAt = turn.startedAt,
}: HistoryTurnProps): TurnParts {
  const { jobId } = turn;
  const lastEventMessageIndex = turn.events.findLastIndex((event) => event.kind === 'message');
  const lastFallbackMessageId = turn.fallbackResponses.at(-1)?.id;
  const ended = !live && !isActiveJobState(turn.state);

  return {
    displayNo: turn.displayNo,
    turnKey: turn.key,
    className,
    opening: (
      <>
        {turn.promptCard !== null ? (
          <TurnPrompt
            goalTurn={turn.goalTurn}
            text={turn.promptCard}
            blockKey={`${jobId}:prompt`}
            attachments={turn.attachments}
          />
        ) : null}
        {turn.messages
          .filter((message) => message.role === 'user' && !message.midTurn)
          .map((message) => (
            <ThreadTurn
              key={message.id}
              message={message}
              goalTurn={turn.goalTurn}
              attachments={filesSentWith(turn, message)}
              blockKey={messageBlockKey(jobId, message.id)}
              busy={busy}
              onRewind={
                rewindAnchorJobId && onRewind
                  ? (content) => onRewind(rewindAnchorJobId, content ?? message.content)
                  : undefined
              }
            />
          ))}
      </>
    ),
    activityLabel: 'conversationPage.runActivity',
    rows: (
      <EventList
        events={turn.events}
        jobId={jobId}
        presentation={presentation}
        completed={isSuccessfulState(turn.state)}
        live={live}
        running={running}
        startedAt={startedAt}
        onInspectEvent={onInspectEvent}
        renderEvent={(event, index, blockKey) => (
          <EventRow
            event={event}
            blockKey={blockKey}
            busy={busy}
            endsTurn={ended && index === lastEventMessageIndex}
            onFork={
              event.kind === 'message' && index === lastEventMessageIndex && onFork
                ? () => onFork(turn.jobId)
                : undefined
            }
          />
        )}
      />
    ),
    underRows: (
      <>
        {turn.fallbackResponses.map((message) => (
          <ThreadTurn
            key={message.id}
            message={message}
            blockKey={messageBlockKey(jobId, message.id)}
            busy={busy}
            endsTurn={ended && message.id === lastFallbackMessageId}
            onFork={
              message.id === lastFallbackMessageId && onFork ? () => onFork(turn.jobId) : undefined
            }
          />
        ))}
        {endedWithoutReply(turn) ? <NoReplyNotice /> : null}
      </>
    ),
    results,
    end: (
      <TurnActionRow
        jobId={jobId}
        onOpenRun={onOpenRun ? () => onOpenRun(jobId, turn.displayNo) : undefined}
        onOpenMeasurements={
          onOpenMeasurements ? () => onOpenMeasurements(jobId, turn.displayNo) : undefined
        }
        className="mb-4"
      />
    ),
  };
}
