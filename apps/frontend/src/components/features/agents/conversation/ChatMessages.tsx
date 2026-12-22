'use client';

import { DISCLOSURE_SUMMARY, DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Fragment, memo, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { ThreadTurn } from './ThreadTurn';
import { EMPTY_TOOL_OUTPUT, lifecyclePhaseLabel } from '../adapt/events';
import {
  eventBlockKey,
  messageBlockKey,
  type ConversationTurnDescription,
} from './conversationTurnNavigation';
import { isActiveJobState, isSuccessfulState } from '../conversationJob';
import type { AgentEvent, ToolUseEvent } from '../types';
import { ReasoningGroup, ReasoningMessage } from './ReasoningMessage';
import { subagentLaunches, subagentStatus, type SubagentLaunch } from './activityOverview';
import { SubagentCall } from './SubagentCall';
import type { InspectTranscriptEvent } from './ToolCallChip';
import { RichToolActivity, ToolActivity, type ToolActivityItem } from './ToolRun';
import { AssistantMessage, UserMessage } from './MessageBubbles';
import { ForkIcon } from './messageIcons';
import { ForkActionButton } from '../fork/ForkActionButton';
import { parseToolActivity, recordedAgentStates, recordedTasks } from './toolActivity';
import { toolNeedsAttention } from './toolSummary';
import type { TranscriptPresentation } from './transcriptPresentation';
import { ProcessSection } from './ProcessSection';
import { LifecycleRow, ModelRetryRow, SandboxSetupRow } from './StatusRows';
import {
  hiddenRows,
  lastDrawnRow,
  lifecycleNeedsAttention,
  setupRun,
  type LifecycleEvent,
} from './transcriptStatus';
import { filesSentWith } from './SentAttachments';
import { TurnActionRow } from './TurnActionRow';
import { TurnSection, type TurnParts } from './TurnSection';
import { NoReplyNotice } from './NoReplyNotice';
import { endedWithoutReply } from './turnReply';
import { useSteerStep } from '../job-detail/conversationMetrics';
import { SteerBadge } from '../trajectory/SteerBadge';

type TranscriptRow = {
  key: string;
  node: ReactNode;
  foldable: boolean;
  process: boolean;
  count: number;
  attemptNo?: number;
};

type RowContext = {
  events: AgentEvent[];
  jobId: string;
  presentation?: TranscriptPresentation;
  completed: boolean;
  onInspectEvent?: InspectTranscriptEvent;
  /**
   * Rows not drawn where they were recorded: calls drawn under the call that started their
   * subagent, and diagnostics outside the Detailed view.
   */
  skipped: ReadonlySet<number>;
  isCompactActivity: (event: AgentEvent, index: number) => boolean;
  /** The turn is running and shows its live attempt, so its newest status is current. */
  live: boolean;
  /** When the turn's newest run started, as its row says. */
  startedAt?: string | null;
  /** The first turn of the owner's first conversation: milestones say what they mean. */
  firstRun: boolean;
  /** The last row drawn, which a status that is still current must be. */
  last: number;
};

/** The reasoning and calls that draw as one run from `start`, and the index after its last. */
function collectRun(
  { events, jobId, completed, skipped, isCompactActivity }: RowContext,
  start: number,
) {
  const first = events[start];
  const owner = first.kind === 'tool_use' ? first.parentToolUseId : undefined;
  const foldable = processMayFold(first);
  const tools: ToolActivityItem[] = [];
  const reasoning: { event: Extract<AgentEvent, { kind: 'thinking' }>; blockKey: string }[] = [];
  let end = start;
  for (; end < events.length; end += 1) {
    if (skipped.has(end)) continue;
    const event = events[end];
    if (
      !isCompactActivity(event, end) ||
      event.attemptNo !== first.attemptNo ||
      // Completed activity can fold around a call that still needs attention. Keep the same
      // partitions in every mode so reading anchors stay put.
      (completed && processMayFold(event) !== foldable) ||
      (event.kind === 'tool_use' ? event.parentToolUseId : undefined) !== owner
    )
      break;
    const blockKey = eventBlockKey(jobId, event, end);
    if (event.kind === 'thinking') reasoning.push({ event, blockKey });
    else if (event.kind === 'tool_use') tools.push({ event, blockKey });
  }
  return { tools, reasoning, end };
}

function runRow(
  { events, jobId, presentation, onInspectEvent }: RowContext,
  start: number,
  { tools, reasoning }: ReturnType<typeof collectRun>,
): TranscriptRow {
  const firstReasoning = reasoning[0];
  return {
    key: eventBlockKey(jobId, events[start], start),
    node: (
      <Fragment>
        {firstReasoning ? (
          <div key="reasoning" data-block-key={firstReasoning.blockKey} className="relative">
            <ReasoningGroup events={reasoning.map((item) => item.event)} />
            {/* Grouped reasoning keeps each reading anchor at its shared section. */}
            {reasoning.slice(1).map((item) => (
              <span
                key={item.blockKey}
                data-block-key={item.blockKey}
                aria-hidden="true"
                className="pointer-events-none absolute inset-0"
              />
            ))}
          </div>
        ) : null}
        {tools.length > 0 ? (
          <ToolActivity key="tools" tools={tools} {...{ presentation, jobId, onInspectEvent }} />
        ) : null}
      </Fragment>
    ),
    foldable: tools.every(({ event: tool }) => processMayFold(tool)),
    process: true,
    count: tools.length + reasoning.length,
    attemptNo: events[start].attemptNo,
  };
}

function subagentRow(
  { events, jobId, presentation, onInspectEvent }: RowContext,
  index: number,
  launch: SubagentLaunch,
  rich: boolean,
): TranscriptRow {
  const event = events[index] as ToolUseEvent;
  const blockKey = eventBlockKey(jobId, event, index);
  const calls = launch.calls.map((call) => ({
    event: events[call] as ToolUseEvent,
    blockKey: eventBlockKey(jobId, events[call], call),
  }));
  return {
    key: blockKey,
    node: (
      <SubagentCall
        event={event}
        blockKey={blockKey}
        calls={calls}
        status={launch.agent && subagentStatus(launch.agent)}
        rich={rich}
        {...{ presentation, jobId, onInspectEvent }}
      />
    ),
    foldable: [event, ...calls.map((call) => call.event)].every(processMayFold),
    process: true,
    count: 1 + calls.length,
    attemptNo: event.attemptNo,
  };
}

/**
 * Neighbouring process rows of one attempt share a section, which Compact folds once completed.
 */
function processSections(
  rows: TranscriptRow[],
  completed: boolean,
  presentation?: TranscriptPresentation,
): ReactNode[] {
  const content: ReactNode[] = [];
  for (let index = 0; index < rows.length; index += 1) {
    const row = rows[index];
    if (!row.process) {
      content.push(<Fragment key={row.key}>{row.node}</Fragment>);
      continue;
    }
    const process = [row];
    while (
      index + 1 < rows.length &&
      rows[index + 1].process &&
      (!completed || rows[index + 1].foldable === row.foldable) &&
      rows[index + 1].attemptNo === row.attemptNo
    ) {
      process.push(rows[++index]);
    }
    content.push(
      <ProcessSection
        key={row.key}
        enabled={completed && presentation === 'compact' && process.every((item) => item.foldable)}
        count={process.reduce((count, item) => count + item.count, 0)}
      >
        {process.map((item) => (
          <Fragment key={item.key}>{item.node}</Fragment>
        ))}
      </ProcessSection>,
    );
  }
  return content;
}

/**
 * A sandbox's setup milestones as one row outside the Detailed view; null where they stay as they
 * are.
 */
function setupRow(context: RowContext, start: number) {
  const { events, jobId, presentation, skipped, live, startedAt, firstRun } = context;
  const run = presentation === 'detailed' ? null : setupRun(events, start, skipped, live);
  if (!run) return null;
  const phases = run.indices.map((index) => ({
    event: events[index] as LifecycleEvent,
    blockKey: eventBlockKey(jobId, events[index], index),
  }));
  const row: TranscriptRow = {
    key: phases[0].blockKey,
    node: <SandboxSetupRow {...{ phases, jobId, startedAt, firstRun }} state={run.state} />,
    // A first run's milestones stay in view when the run's steps fold.
    foldable: run.state === 'ready' && !firstRun,
    process: true,
    count: 1,
    attemptNo: events[start].attemptNo,
  };
  return { row, end: run.indices[run.indices.length - 1] };
}

function eventRow(
  context: RowContext,
  index: number,
  renderEvent: (event: AgentEvent, index: number, blockKey: string) => ReactNode,
): TranscriptRow {
  const { events, jobId, live, last, firstRun } = context;
  const event = events[index];
  const blockKey = eventBlockKey(jobId, event, index);
  return {
    key: blockKey,
    node:
      event.kind === 'model_retry' ? (
        // Still being retried only while it is the running turn's newest row.
        <ModelRetryRow event={event} blockKey={blockKey} live={live && index === last} />
      ) : (
        renderEvent(event, index, blockKey)
      ),
    foldable: processMayFold(event) && !(firstRun && event.kind === 'lifecycle'),
    process: isProcessEvent(event),
    count: 1,
    attemptNo: event.attemptNo,
  };
}

/**
 * Consecutive reasoning and calls share one activity group. A call that started a subagent is a
 * row of its own when that subagent's calls are here, with them drawn under it.
 */
export function EventList({
  events,
  jobId,
  showActivityDetails = true,
  presentation,
  completed = false,
  live = false,
  startedAt,
  firstRun = false,
  onInspectEvent,
  finalMessage = -1,
  renderEvent = (event, index, blockKey) => (
    <EventRow
      {...{ event, blockKey, firstRun, presentation, jobId, onInspectEvent }}
      endsTurn={index === finalMessage}
    />
  ),
}: {
  events: AgentEvent[];
  jobId: string;
  /** The place in `events` of the message an ended agent finished with. */
  finalMessage?: number;
  /** Draws a row on its own; reasoning and tool groups use the shared transcript views. */
  renderEvent?: (event: AgentEvent, index: number, blockKey: string) => ReactNode;
  /** Keep delegation calls compact when their overview is shown elsewhere. */
  showActivityDetails?: boolean;
  presentation?: TranscriptPresentation;
  /** Only a recorded completed turn may fold. */
  completed?: boolean;
  live?: boolean;
  /** When the turn's newest run started, as its row says. */
  startedAt?: string | null;
  firstRun?: boolean;
  onInspectEvent?: InspectTranscriptEvent;
}) {
  const rows: TranscriptRow[] = [];
  const richActivity =
    presentation === 'detailed' || (presentation !== 'compact' && showActivityDetails);
  const launches = new Map(
    [...subagentLaunches(events)].filter(([, { calls }]) => calls.length > 0),
  );
  const hidden = new Set(hiddenRows(events, presentation));
  const context: RowContext = {
    events,
    jobId,
    presentation,
    completed,
    onInspectEvent,
    skipped: new Set([...hidden, ...[...launches.values()].flatMap(({ calls }) => calls)]),
    isCompactActivity: (event, index) =>
      event.kind === 'thinking' ||
      (event.kind === 'tool_use' &&
        !launches.has(index) &&
        (!richActivity || !parseToolActivity(event.tool, event.input, event.mcpServer))),
    live,
    startedAt,
    firstRun,
    last: lastDrawnRow(events, hidden),
  };

  for (let index = 0; index < events.length; index += 1) {
    if (context.skipped.has(index)) continue;
    const launch = launches.get(index);
    const setup = launch ? null : setupRow(context, index);
    if (launch) {
      rows.push(subagentRow(context, index, launch, richActivity));
    } else if (setup) {
      rows.push(setup.row);
      index = setup.end;
    } else if (context.isCompactActivity(events[index], index)) {
      const run = collectRun(context, index);
      rows.push(runRow(context, index, run));
      index = run.end - 1;
    } else {
      rows.push(eventRow(context, index, renderEvent));
    }
  }
  return <>{processSections(rows, completed, presentation)}</>;
}

/** Input, replies and incomplete or failed records stay readable. */
function processMayFold(event: AgentEvent): boolean {
  if (event.kind === 'tool_use') {
    if (toolNeedsAttention(event)) return false;
    const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
    if (activity) {
      const output = event.output?.join('\n');
      const states =
        activity.kind === 'tasks'
          ? [...activity.tasks, ...recordedTasks(output)]
          : [...activity.states, ...recordedAgentStates(output)];
      // A successful tool response does not establish that its delegated work succeeded.
      if (states.some(({ status }) => !['completed', 'deleted', 'shutdown'].includes(status ?? '')))
        return false;
    }
    return true;
  }
  if (event.kind === 'thinking' || event.kind === 'model_retry') return true;
  if (event.kind === 'lifecycle')
    return lifecyclePhaseLabel(event.text).milestone && !lifecycleNeedsAttention(event.text);
  return false;
}

function isProcessEvent(event: AgentEvent): boolean {
  return event.kind === 'tool_use' || processMayFold(event);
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
        <SteerBadge steer={{ duringStep: duringStep ?? null }} pending={duringStep === undefined} />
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
  presentation,
  jobId,
  onInspectEvent,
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
  presentation?: TranscriptPresentation;
  jobId?: string;
  onInspectEvent?: InspectTranscriptEvent;
}) {
  const t = useT();
  if (event.kind === 'lifecycle')
    return (
      <LifecycleRow
        text={event.text}
        blockKey={blockKey}
        firstRun={firstRun}
        diagnostic={event.diagnostic}
        diagnosticReasons={event.diagnosticReasons}
        detailed={presentation === 'detailed'}
      />
    );
  if (event.kind === 'model_retry') return <ModelRetryRow event={event} blockKey={blockKey} />;
  if (event.kind === 'thinking') return <ReasoningMessage event={event} blockKey={blockKey} />;
  if (event.kind === 'message') {
    return (
      <AssistantMessage
        text={event.text}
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
  if (event.kind === 'tool_use')
    return (
      <RichToolActivity
        event={event}
        blockKey={blockKey}
        {...{ presentation, jobId, onInspectEvent }}
      />
    );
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

/** Drawn again only when its own props change (see `RichToolActivity`). */
export const EventRow = memo(EventRowView);

interface HistoryTurnProps {
  turn: ConversationTurnDescription;
  rewindAnchorJobId?: string;
  busy: boolean;
  onFork?: (jobId: string) => void;
  onRewind?: (jobId: string, prompt: string) => void;
  onOpenRun?: (jobId: string, turnNo: number) => void;
  showActivityDetails?: boolean;
  presentation?: TranscriptPresentation;
  onInspectEvent?: InspectTranscriptEvent;
  results?: ReactNode;
  className?: string;
  live?: boolean;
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
  showActivityDetails = true,
  presentation,
  onInspectEvent,
  results,
  className,
  live = false,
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
          <UserMessage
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
    activityLabel: `Run ${turn.displayNo} agent activity`,
    rows: (
      <EventList
        events={turn.events}
        jobId={jobId}
        showActivityDetails={showActivityDetails}
        presentation={presentation}
        completed={isSuccessfulState(turn.state)}
        live={live}
        startedAt={startedAt}
        onInspectEvent={onInspectEvent}
        renderEvent={(event, index, blockKey) => (
          <EventRow
            event={event}
            blockKey={blockKey}
            busy={busy}
            presentation={presentation}
            jobId={jobId}
            onInspectEvent={onInspectEvent}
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
        {endedWithoutReply(turn) ? <NoReplyNotice followUp={false} /> : null}
      </>
    ),
    results,
    end: (
      <TurnActionRow
        jobId={jobId}
        onOpenRun={onOpenRun ? () => onOpenRun(jobId, turn.displayNo) : undefined}
        className="mb-4"
      />
    ),
  };
}
