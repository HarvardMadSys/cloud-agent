'use client';

import { Fragment, memo, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { Markdown } from '@/components/ui/Markdown';
import { useT } from '@/components/providers';
import { ThreadTurn } from './ThreadTurn';
export { ThreadTurn } from './ThreadTurn';
import type { Translator } from '@/lib/i18n/translate';
import { lifecyclePhaseLabel } from '../adapt/events';
import {
  eventBlockKey,
  messageBlockKey,
  type ConversationTurnDescription,
} from './conversationTurnNavigation';
import type { AgentEvent } from '../types';
import { ReasoningGroup, ReasoningMessage } from './ReasoningMessage';
import { subagentLaunches, subagentStatus, type SubagentLaunch } from './activityOverview';
import { SubagentCall } from './SubagentCall';
import type { InspectTranscriptEvent, ToolUseEvent } from './ToolCallChip';
import { RichToolActivity, ToolActivity, type ToolActivityItem } from './ToolRun';
import { CopyIcon, ForkIcon, RewindIcon } from './messageIcons';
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

export type { InspectTranscriptEvent } from './ToolCallChip';

/** One row of a transcript: an event, a run of reasoning and calls, or a subagent's start. */
type TranscriptRow = {
  key: string;
  node: ReactNode;
  foldable: boolean;
  process: boolean;
  count: number;
  attemptNo?: number;
};

/** What every row of one list is drawn with. */
type RowContext = {
  events: AgentEvent[];
  jobId: string;
  presentation?: TranscriptPresentation;
  completed: boolean;
  onInspectEvent?: InspectTranscriptEvent;
  /**
   * Rows not drawn where they were recorded: calls drawn under the call that
   * started their subagent, and diagnostics outside the Detailed view.
   */
  skipped: ReadonlySet<number>;
  isCompactActivity: (event: AgentEvent, index: number) => boolean;
  /** The turn is running and shows its live attempt, so its newest status is current. */
  live: boolean;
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
    // A subagent's call drawn under the call that started it leaves no gap,
    // and neither does a diagnostic this view leaves out.
    if (skipped.has(end)) continue;
    const event = events[end];
    if (
      !isCompactActivity(event, end) ||
      event.attemptNo !== first.attemptNo ||
      // Completed activity can fold around a call that still needs attention.
      // Keep the same partitions in every mode so reading anchors stay put.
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

/** A run of reasoning and calls, as one row. */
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
            {/* The group owns its anchors outside the collapsed disclosure;
                the shared view keeps standalone and grouped reasoning identical. */}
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

/** A call that started a subagent, as a row with the calls its subagent made under it. */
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

/** Neighbouring process rows of one attempt share a section, which compact folds once completed. */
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
 * A sandbox's setup milestones as one row, outside the Detailed view, while
 * the sandbox is getting ready or once it is; null where they stay as they are.
 */
function setupRow(context: RowContext, start: number) {
  const { events, jobId, presentation, skipped, live, firstRun } = context;
  const run = presentation === 'detailed' ? null : setupRun(events, start, skipped, live);
  if (!run) return null;
  const phases = run.indices.map((index) => ({
    event: events[index] as LifecycleEvent,
    blockKey: eventBlockKey(jobId, events[index], index),
  }));
  const row: TranscriptRow = {
    key: phases[0].blockKey,
    node: <SandboxSetupRow phases={phases} state={run.state} firstRun={firstRun} />,
    foldable: run.state === 'ready',
    process: true,
    count: 1,
    attemptNo: events[start].attemptNo,
  };
  return { row, end: run.indices[run.indices.length - 1] };
}

/** One recorded event as a row of its own. */
function eventRow(
  context: RowContext,
  index: number,
  renderEvent: (event: AgentEvent, index: number, blockKey: string) => ReactNode,
): TranscriptRow {
  const { events, jobId, presentation, onInspectEvent, live, last } = context;
  const event = events[index];
  const blockKey = eventBlockKey(jobId, event, index);
  let node: ReactNode;
  if (event.kind === 'tool_use' && presentation !== undefined) {
    node = (
      <RichToolActivity
        event={event}
        blockKey={blockKey}
        {...{ presentation, jobId, onInspectEvent }}
      />
    );
  } else if (event.kind === 'model_retry') {
    // Still being retried only while it is the running turn's newest row.
    node = <ModelRetryRow event={event} blockKey={blockKey} live={live && index === last} />;
  } else {
    node = renderEvent(event, index, blockKey);
  }
  return {
    key: blockKey,
    node,
    foldable: processMayFold(event),
    process: isProcessEvent(event),
    count: 1,
    attemptNo: event.attemptNo,
  };
}

/**
 * Consecutive reasoning and calls share one activity group. A call that
 * started a subagent whose calls are here is a row of its own, with those
 * calls drawn under it instead of where they were recorded; one whose
 * subagent made none here, such as while the subagent pane shows its work,
 * stays a chip among the calls around it. A sandbox's setup milestones are
 * one row that changes in place, which the Detailed view lists one by one,
 * and only that view lists diagnostics.
 */
export function EventList({
  events,
  jobId,
  renderEvent,
  showActivityDetails = true,
  presentation,
  completed = false,
  live = false,
  firstRun = false,
  onInspectEvent,
}: {
  events: AgentEvent[];
  jobId: string;
  /** Ungrouped rows; reasoning and tool groups use the shared transcript views. */
  renderEvent: (event: AgentEvent, index: number, blockKey: string) => ReactNode;
  /** Keep task/delegation calls compact when their overview is shown elsewhere. */
  showActivityDetails?: boolean;
  presentation?: TranscriptPresentation;
  /** Only a recorded completed turn may fold. Failed/interrupted/unknown turns stay open. */
  completed?: boolean;
  /** The turn is running and these are its live attempt's rows. */
  live?: boolean;
  /** The first turn of the owner's first conversation: milestones say what they mean. */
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

/** Fold classified process rows; input, replies and incomplete/error records stay readable. */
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
  if (event.kind === 'terminal') return event.isError === false;
  if (event.kind === 'lifecycle')
    return lifecyclePhaseLabel(event.text).milestone && !lifecycleNeedsAttention(event.text);
  return false;
}

function isProcessEvent(event: AgentEvent): boolean {
  return (
    event.kind === 'tool_use' ||
    event.kind === 'thinking' ||
    event.kind === 'terminal' ||
    event.kind === 'model_retry' ||
    (event.kind === 'lifecycle' &&
      lifecyclePhaseLabel(event.text).milestone &&
      !lifecycleNeedsAttention(event.text))
  );
}

async function copyMessage(content: string, t: Translator) {
  try {
    await navigator.clipboard.writeText(content);
    toast.success(t('transcript.copied'));
  } catch {
    toast.error(t('transcript.copyFailed'));
  }
}

export function MessageActionButton({
  label,
  onClick,
  disabled,
  children,
}: {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={label}
      className="ui-focus-ring inline-flex min-h-9 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-xs text-gray-500 dark:text-gray-400 hover:bg-gray-100 dark:hover:bg-white/10 hover:text-gray-700 dark:hover:text-gray-200 disabled:opacity-40"
    >
      {children}
    </button>
  );
}

/** Actions stay visible on touch; hover and keyboard focus reveal them on desktop. */
function MessageActions({
  align = 'start',
  className = '',
  children,
}: {
  align?: 'start' | 'end';
  className?: string;
  children: ReactNode;
}) {
  return (
    <div
      className={`mt-1 flex flex-wrap gap-1 opacity-100 transition-opacity md:opacity-0 focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:!opacity-100 [@media(pointer:coarse)]:!opacity-100 ${
        align === 'end' ? 'justify-end' : ''
      } ${className}`}
    >
      {children}
    </div>
  );
}

/** Compact messages keep Copy beside the content without reserving an action row. */
function MessageContent({
  text,
  presentation,
}: {
  text: string;
  presentation?: TranscriptPresentation;
}) {
  const t = useT();
  if (presentation !== 'compact') return <Markdown text={text} />;
  return (
    <div className="flex items-start gap-2">
      <div className="min-w-0 flex-1">
        <Markdown text={text} />
      </div>
      <button
        type="button"
        aria-label={t('transcript.copyMessage')}
        title={t('transcript.copyMessage')}
        onClick={() => void copyMessage(text, t)}
        className="ui-focus-ring inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-gray-500 transition-opacity hover:bg-gray-100 hover:text-gray-700 md:opacity-0 group-hover:opacity-100 focus-visible:opacity-100 dark:text-gray-400 dark:hover:bg-white/10 dark:hover:text-gray-200 [@media(hover:none)]:!opacity-100 [@media(pointer:coarse)]:!opacity-100 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11"
      >
        <CopyIcon />
      </button>
    </div>
  );
}

export function AssistantMessage({
  text,
  extraActions,
  footer,
  blockKey,
  presentation,
}: {
  text: string;
  extraActions?: ReactNode;
  footer?: ReactNode;
  /** Stable row identity, so a layout change never moves a reader off it. */
  blockKey?: string;
  presentation?: TranscriptPresentation;
}) {
  const t = useT();
  const actions =
    presentation !== 'compact' || extraActions ? (
      <MessageActions>
        {presentation !== 'compact' ? (
          <MessageActionButton
            label={t('transcript.copyMessage')}
            onClick={() => void copyMessage(text, t)}
          >
            <CopyIcon />
            {t('transcript.copy')}
          </MessageActionButton>
        ) : null}
        {extraActions}
      </MessageActions>
    ) : null;
  return (
    <div data-block-key={blockKey} className="group py-3 text-gray-800 dark:text-gray-200">
      <MessageContent text={text} presentation={presentation} />
      {footer ? (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
          {footer}
          {actions}
        </div>
      ) : (
        actions
      )}
    </div>
  );
}

export function UserMessage({
  text,
  blockKey,
  busy,
  onRewind,
}: {
  text: string;
  blockKey?: string;
  busy?: boolean;
  onRewind?: () => void;
}) {
  const t = useT();
  return (
    <div data-block-key={blockKey} className="group my-3 ml-auto w-fit max-w-[88%]">
      {/* Copy rides inside the bubble as an icon, so the bubble is only as tall
          and as wide as what was sent. */}
      <div className="min-w-0 rounded-2xl rounded-tr-md bg-gray-100 py-2 pl-3.5 pr-2 text-sm leading-6 text-gray-900 ring-1 ring-inset ring-gray-900/[0.04] dark:bg-white/[0.07] dark:text-gray-100 dark:ring-white/[0.06]">
        <MessageContent text={text} presentation="compact" />
      </div>
      {onRewind ? (
        <MessageActions align="end" className="mt-0">
          <MessageActionButton label={t('transcript.rewind')} onClick={onRewind} disabled={busy}>
            <RewindIcon />
            {t('transcript.rewind')}
          </MessageActionButton>
        </MessageActions>
      ) : null}
    </div>
  );
}

function EventRowView({
  event,
  onFork,
  busy,
  footer,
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
  /** Stable row identity, so a layout change never moves a reader off it. */
  blockKey?: string;
  /** The first turn of the owner's first conversation: milestones say what they mean. */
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
        footer={footer}
        blockKey={blockKey}
        presentation={presentation}
        extraActions={
          onFork ? (
            <MessageActionButton label={t('transcript.forkHere')} onClick={onFork} disabled={busy}>
              <ForkIcon />
              {t('transcript.forkHere')}
            </MessageActionButton>
          ) : undefined
        }
      />
    );
  }
  if (event.kind === 'user_message') return <UserMessage text={event.text} blockKey={blockKey} />;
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
          className={`cursor-pointer px-3 py-2 text-[13px] ${event.isError ? 'text-rose-600 dark:text-rose-400' : 'text-gray-500 dark:text-gray-400'}`}
        >
          {t('transcript.unmatchedResult')}
          {event.cancelled
            ? ` · ${t('transcript.callCancelled')}`
            : event.isError
              ? ` · ${t('transcript.callFailed')}`
              : ''}
        </summary>
        <pre className="m-3 max-h-72 overflow-auto whitespace-pre-wrap rounded-md bg-gray-950 px-3 py-2.5 font-mono text-xs text-gray-200">
          {event.text || 'Command completed with no output.'}
        </pre>
      </details>
    );
  }
  if (event.kind === 'terminal') {
    return (
      <pre
        data-block-key={blockKey}
        className="my-1 max-h-72 overflow-auto whitespace-pre-wrap rounded-md bg-gray-950 px-3 py-2.5 font-mono text-xs text-gray-200"
      >
        {event.text}
      </pre>
    );
  }
  return null;
}

/** One transcript row, drawn again only when its own props change (see `RichToolActivity`). */
export const EventRow = memo(EventRowView);

export function HistoryTurn({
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
}: {
  turn: ConversationTurnDescription;
  rewindAnchorJobId?: string;
  busy: boolean;
  onFork?: (jobId: string) => void;
  onRewind?: (jobId: string, prompt: string) => void;
  onOpenRun?: (jobId: string, turnNo: number) => void;
  showActivityDetails?: boolean;
  presentation?: TranscriptPresentation;
  onInspectEvent?: InspectTranscriptEvent;
  /** Recorded artifacts stay within this turn's navigation boundary. */
  results?: ReactNode;
  /** For the turn's section, such as how the browser may skip laying it out. */
  className?: string;
  /** The turn is running and shows its live attempt, so its newest status is current. */
  live?: boolean;
}) {
  // Rendered once, from the turn description the navigation rail also reads.
  const t = useT();
  const { jobId } = turn;
  const lastEventMessageIndex = turn.events.findLastIndex((event) => event.kind === 'message');
  const lastFallbackMessageId = turn.fallbackResponses.at(-1)?.id;

  return (
    <section aria-label={`Turn ${turn.displayNo}`} data-turn-key={turn.key} className={className}>
      {turn.promptCard !== null ? (
        <UserMessage text={turn.promptCard} blockKey={`${jobId}:prompt`} />
      ) : null}
      {/* The prompt opens the turn; a message sent into it reads where it arrived. */}
      {turn.messages
        .filter((message) => message.role === 'user' && !message.midTurn)
        .map((message) => (
          <ThreadTurn
            key={message.id}
            message={message}
            goalTurn={turn.goalTurn}
            presentation={presentation}
            blockKey={messageBlockKey(jobId, message.id)}
            busy={busy}
            onRewind={
              rewindAnchorJobId && onRewind
                ? (content) => onRewind(rewindAnchorJobId, content ?? message.content)
                : undefined
            }
          />
        ))}
      <div aria-label={`Turn ${turn.displayNo} agent activity`} className="mt-2">
        <EventList
          events={turn.events}
          jobId={jobId}
          showActivityDetails={showActivityDetails}
          presentation={presentation}
          completed={turn.state === 'done' || turn.state === 'needs_review'}
          live={live}
          onInspectEvent={onInspectEvent}
          renderEvent={(event, index, blockKey) => (
            <EventRow
              event={event}
              blockKey={blockKey}
              busy={busy}
              presentation={presentation}
              jobId={jobId}
              onInspectEvent={onInspectEvent}
              onFork={
                event.kind === 'message' && index === lastEventMessageIndex && onFork
                  ? () => onFork(turn.jobId)
                  : undefined
              }
            />
          )}
        />
        {turn.fallbackResponses.map((message) => (
          <ThreadTurn
            key={message.id}
            message={message}
            blockKey={messageBlockKey(jobId, message.id)}
            presentation={presentation}
            busy={busy}
            onFork={
              message.id === lastFallbackMessageId && onFork ? () => onFork(turn.jobId) : undefined
            }
          />
        ))}
      </div>
      {results}
      {onOpenRun ? (
        <div className="mb-4 mt-2 flex justify-end text-[11px] text-muted">
          <button
            type="button"
            onClick={() => onOpenRun(turn.jobId, turn.displayNo)}
            className="inline-flex items-center rounded px-1.5 py-0.5 transition-colors hover:bg-gray-100 hover:text-gray-900 dark:hover:bg-white/10 dark:hover:text-gray-100 [@media(pointer:coarse)]:min-h-11"
          >
            {t('transcript.viewExecution')}
          </button>
        </div>
      ) : null}
    </section>
  );
}
