'use client';

import { Fragment, memo, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';

import { Markdown } from '@/components/ui/Markdown';
import { useT } from '@/components/providers';
import { ThreadTurn } from './ThreadTurn';
export { ThreadTurn } from './ThreadTurn';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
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
import { Chevron } from './activityIcons';
import { CopyIcon, ForkIcon, RewindIcon } from './messageIcons';
import { parseToolActivity, recordedAgentStates, recordedTasks } from './toolActivity';
import { toolNeedsAttention } from './toolSummary';
import type { TranscriptPresentation } from './transcriptPresentation';
import { ProcessDisclosureState, type DisclosureState } from './transcriptDisclosure';
import { drawsSame } from './drawsSame';

export type { InspectTranscriptEvent } from './ToolCallChip';

// What a first run's milestones mean, said once: on the first turn of the
// owner's first conversation, and never again. The rest need no gloss.
const FIRST_RUN_CAPTIONS: Partial<Record<string, TranslationKey>> = {
  started: 'firstRun.started',
  workspace_preparing: 'firstRun.preparing',
  checked_out: 'firstRun.checkedOut',
  workspace_created: 'firstRun.workspaceCreated',
};

function LifecycleRow({
  text,
  blockKey,
  firstRun = false,
}: {
  text: string;
  blockKey?: string;
  firstRun?: boolean;
}) {
  const t = useT();
  const { text: label, milestone } = lifecyclePhaseLabel(text);
  const attention = lifecycleNeedsAttention(text);

  // A phase this build does not recognise is a diagnostic, not an achievement:
  // no tick, muted, and clearly a passthrough of what the runtime said.
  if (!milestone) {
    return (
      <div data-block-key={blockKey} className="flex items-center gap-2.5 py-1 text-xs text-muted">
        <span className="h-1 w-1 rounded-full bg-gray-300 dark:bg-gray-600" />
        <span className="font-mono">{label}</span>
      </div>
    );
  }

  const caption = firstRun ? FIRST_RUN_CAPTIONS[text.trim().toLowerCase()] : undefined;
  const row = (
    <div
      data-block-key={caption ? undefined : blockKey}
      className={`flex items-center gap-2.5 ${caption ? 'pt-2' : 'py-2'} text-[13px] text-gray-500 dark:text-gray-400`}
    >
      <span className="flex h-4 w-4 items-center justify-center rounded-full bg-gray-100 dark:bg-white/5 text-gray-500 dark:text-gray-400">
        <svg
          aria-hidden="true"
          className="h-3 w-3"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2.5}
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            d={attention ? 'm7 7 10 10M7 17 17 7' : 'm6 12 4 4 8-9'}
          />
        </svg>
      </span>
      <span className="capitalize">{label}</span>
    </div>
  );
  if (!caption) return row;
  return (
    <div data-block-key={blockKey} className="pb-2">
      {row}
      <p className="ml-[26px] mt-0.5 text-xs leading-relaxed text-muted">{t(caption)}</p>
    </div>
  );
}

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
  /** Calls drawn under the call that started their subagent, not where they were recorded. */
  nested: ReadonlySet<number>;
  isCompactActivity: (event: AgentEvent, index: number) => boolean;
};

/** The reasoning and calls that draw as one run from `start`, and the index after its last. */
function collectRun(
  { events, jobId, completed, nested, isCompactActivity }: RowContext,
  start: number,
) {
  const first = events[start];
  const owner = first.kind === 'tool_use' ? first.parentToolUseId : undefined;
  const foldable = processMayFold(first);
  const tools: ToolActivityItem[] = [];
  const reasoning: { event: Extract<AgentEvent, { kind: 'thinking' }>; blockKey: string }[] = [];
  let end = start;
  for (; end < events.length; end += 1) {
    // A subagent's call drawn under the call that started it leaves no gap.
    if (nested.has(end)) continue;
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
 * Consecutive reasoning and calls share one activity group. A call that
 * started a subagent whose calls are here is a row of its own, with those
 * calls drawn under it instead of where they were recorded; one whose
 * subagent made none here, such as while the subagent pane shows its work,
 * stays a chip among the calls around it.
 */
export function EventList({
  events,
  jobId,
  renderEvent,
  showActivityDetails = true,
  presentation,
  completed = false,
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
  onInspectEvent?: InspectTranscriptEvent;
}) {
  const rows: TranscriptRow[] = [];
  const richActivity =
    presentation === 'detailed' || (presentation !== 'compact' && showActivityDetails);
  const launches = new Map(
    [...subagentLaunches(events)].filter(([, { calls }]) => calls.length > 0),
  );
  const context: RowContext = {
    events,
    jobId,
    presentation,
    completed,
    onInspectEvent,
    nested: new Set([...launches.values()].flatMap(({ calls }) => calls)),
    isCompactActivity: (event, index) =>
      event.kind === 'thinking' ||
      (event.kind === 'tool_use' &&
        !launches.has(index) &&
        (!richActivity || !parseToolActivity(event.tool, event.input, event.mcpServer))),
  };

  for (let index = 0; index < events.length; index += 1) {
    if (context.nested.has(index)) continue;
    const event = events[index];
    const launch = launches.get(index);
    if (launch) {
      rows.push(subagentRow(context, index, launch, richActivity));
    } else if (context.isCompactActivity(event, index)) {
      const run = collectRun(context, index);
      rows.push(runRow(context, index, run));
      index = run.end - 1;
    } else {
      const blockKey = eventBlockKey(jobId, event, index);
      rows.push({
        key: blockKey,
        node:
          event.kind === 'tool_use' && presentation !== undefined ? (
            <RichToolActivity
              event={event}
              blockKey={blockKey}
              {...{ presentation, jobId, onInspectEvent }}
            />
          ) : (
            renderEvent(event, index, blockKey)
          ),
        foldable: processMayFold(event),
        process: isProcessEvent(event),
        count: 1,
        attemptNo: event.attemptNo,
      });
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
  if (event.kind === 'thinking') return true;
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
    (event.kind === 'lifecycle' &&
      lifecyclePhaseLabel(event.text).milestone &&
      !lifecycleNeedsAttention(event.text))
  );
}

function lifecycleNeedsAttention(text: string): boolean {
  const phase = text.trim().toLowerCase();
  return phase === 'cancelled_by_owner' || phase.includes('superseded');
}

function ProcessDisclosure({
  enabled,
  count,
  children,
}: {
  enabled: boolean;
  count: number;
  children: ReactNode;
}) {
  const t = useT();
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    setExpanded(false);
  }, [enabled]);
  const bodyId = useId();
  const states = useRef(new Map<string, DisclosureState>());
  const collapsed = enabled && !expanded;
  return (
    <section data-transcript-process data-transcript-process-collapsed={collapsed || undefined}>
      {enabled ? (
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => setExpanded((value) => !value)}
          className="my-2 inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-gray-500 hover:bg-gray-100 focus-visible:outline-crimson dark:text-gray-400 dark:hover:bg-white/5"
        >
          <Chevron className={expanded ? 'rotate-90' : ''} />
          {t(expanded ? 'transcript.hideProcess' : 'transcript.showProcess', { count })}
        </button>
      ) : null}
      <div id={bodyId} hidden={collapsed} aria-label={t('transcript.process')}>
        <ProcessDisclosureState.Provider value={states.current}>
          {collapsed ? null : children}
        </ProcessDisclosureState.Provider>
      </div>
    </section>
  );
}

// A section whose rows draw as they did is left as it was: a streamed event
// changes the newest rows, not the sections before them.
const ProcessSection = memo(
  ProcessDisclosure,
  (previous, next) =>
    previous.enabled === next.enabled &&
    previous.count === next.count &&
    drawsSame(previous.children, next.children),
);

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
    return <LifecycleRow text={event.text} blockKey={blockKey} firstRun={firstRun} />;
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
            ? ` · ${t('transcript.callInterrupted')}`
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
