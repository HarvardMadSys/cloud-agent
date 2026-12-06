'use client';

// A run of ordinary tool calls in the transcript: a row of chips that names the
// calls, and the disclosure that shows each call's input and result.
//
// Subagents work beside the main agent, so their calls arrive interleaved with
// its own. Their calls that returned normally fold into one chip that counts
// them, and a run stays one row however many subagents are at work. A
// subagent's call that failed, was interrupted or still waits keeps a chip of
// its own, as does one that starts a subagent. The disclosure lists every call,
// folded ones included, and each subagent's own conversation shows its calls.

import { memo, useId } from 'react';

import { useT } from '@/components/providers';
import type { AgentEvent } from '../types';
import { SubagentSwitch } from './SubagentSwitch';
import { Chevron, SubagentsIcon, ToolIcon } from './activityIcons';
import { parseToolActivity } from './toolActivity';
import { toolNeedsAttention, toolSummary } from './toolSummary';
import type { TranscriptPresentation } from './transcriptPresentation';
import { useToolDisclosure } from './transcriptDisclosure';

export type InspectTranscriptEvent = (event: AgentEvent, jobId: string) => void;

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

/** One call of a run, with the reading anchor it keeps. */
export type ToolActivityItem = {
  event: ToolUseEvent;
  blockKey?: string;
};

type CallActions = { jobId?: string; onInspectEvent?: InspectTranscriptEvent };

export function toolResultLabel(event: ToolUseEvent, t: ReturnType<typeof useT>): string {
  return t(
    event.resultState === 'unknown'
      ? 'transcript.callUnknown'
      : event.resultState === 'cancelled'
        ? 'transcript.callInterrupted'
        : event.outputIsError || event.resultState === 'failed'
          ? 'transcript.callFailed'
          : event.resultState === 'not_recorded'
            ? 'transcript.callNotRecorded'
            : event.resultState === 'waiting'
              ? 'transcript.callWaiting'
              : event.resultState === 'received' || event.output !== undefined
                ? 'transcript.callReceived'
                : 'transcript.callNotRecorded',
  );
}

/** A run's chip: a call of its own, or subagents' calls folded into one. */
export type ToolChip =
  | { kind: 'call'; tool: ToolActivityItem }
  | { kind: 'subagents'; calls: ToolActivityItem[] };

/** A subagent's call that returned normally and starts no subagent of its own. */
function foldsIntoSubagents(event: ToolUseEvent): boolean {
  return (
    Boolean(event.parentToolUseId) &&
    !toolNeedsAttention(event) &&
    parseToolActivity(event.tool, event.input, event.mcpServer)?.kind !== 'delegation'
  );
}

/**
 * A run's chips, in the order of its calls. Two or more calls that fold become
 * one chip where the first of them stood; a lone one keeps its own.
 */
export function toolChips(tools: readonly ToolActivityItem[]): ToolChip[] {
  const folded = tools.filter(({ event }) => foldsIntoSubagents(event));
  if (folded.length < 2) return tools.map((tool) => ({ kind: 'call', tool }));
  const fold = new Set(folded);
  return tools.flatMap((tool): ToolChip[] => {
    if (!fold.has(tool)) return [{ kind: 'call', tool }];
    return tool === folded[0] ? [{ kind: 'subagents', calls: folded }] : [];
  });
}

/** Marks a call a subagent made; its title names the delegation. */
function SubagentMark({ owner }: { owner: string }) {
  const t = useT();
  return (
    <span
      title={t('transcript.delegatedBy', { id: owner })}
      className="text-[10px] text-gray-600 dark:text-gray-400"
    >
      {t('transcript.subagentTool')}
    </span>
  );
}

/** What a call ran on, which opens the inspector where the page has one. */
function CallLabel({
  event,
  label,
  jobId,
  onInspectEvent,
}: { event: ToolUseEvent; label: string } & CallActions) {
  const t = useT();
  if (!onInspectEvent || !jobId) {
    return (
      <span className="max-w-80 truncate font-medium text-gray-700 dark:text-gray-300">
        {label}
      </span>
    );
  }
  return (
    <button
      type="button"
      onClick={() => onInspectEvent(event, jobId)}
      aria-label={t('transcript.inspectTool', { summary: toolSummary(event) })}
      className="ui-focus-ring max-w-80 truncate rounded text-left font-medium text-gray-700 hover:text-gray-900 dark:text-gray-300 dark:hover:text-gray-100"
    >
      {label}
    </button>
  );
}

function CallChip({
  tool: { event, blockKey },
  presentation,
  jobId,
  onInspectEvent,
}: { tool: ToolActivityItem; presentation?: TranscriptPresentation } & CallActions) {
  const t = useT();
  const result = toolResultLabel(event, t);
  return (
    <li
      data-block-key={blockKey}
      title={`${toolSummary(event)} · ${result}`}
      className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-gray-100 px-2 py-1 dark:bg-gray-800"
    >
      <ToolIcon tool={event.tool} />
      {event.parentToolUseId ? <SubagentMark owner={event.parentToolUseId} /> : null}
      {/* Compact shows the tool alone; richer views add what it ran on. */}
      <CallLabel
        event={event}
        label={presentation === 'compact' ? event.tool : toolSummary(event)}
        jobId={jobId}
        onInspectEvent={onInspectEvent}
      />
      {event.diffStat ? (
        <span className="max-w-20 truncate font-mono" title={event.diffStat}>
          {event.diffStat}
        </span>
      ) : null}
      <span
        className={
          event.outputIsError || event.resultState === 'failed'
            ? 'text-rose-600 dark:text-rose-400'
            : 'text-gray-500 dark:text-gray-400'
        }
      >
        {result}
      </span>
      <SubagentSwitch event={event} jobId={jobId} compact />
    </li>
  );
}

/**
 * Subagents' calls that returned normally, counted on one chip. Each keeps its
 * reading anchor here: the first on the chip, the others laid over it, as
 * grouped reasoning keeps its own.
 */
function SubagentCallsChip({ calls }: { calls: ToolActivityItem[] }) {
  const t = useT();
  const agents = new Set(calls.map(({ event }) => event.parentToolUseId)).size;
  const [first, ...rest] = calls;
  return (
    <li
      data-block-key={first.blockKey}
      className="relative inline-flex shrink-0 items-center gap-1.5 rounded-md bg-gray-100 px-2 py-1 dark:bg-gray-800"
    >
      <SubagentsIcon />
      <span className="font-medium text-gray-700 dark:text-gray-300">
        {t(agents === 1 ? 'transcript.subagentCalls.one' : 'transcript.subagentCalls.other', {
          calls: calls.length,
          agents,
        })}
      </span>
      {rest.map(({ blockKey }, index) => (
        <span
          key={blockKey ?? index}
          data-block-key={blockKey}
          aria-hidden="true"
          className="pointer-events-none absolute inset-0"
        />
      ))}
    </li>
  );
}

/** One call's input and result, in the run's disclosure. */
function CallDetails({
  tool: { event },
  number,
  folded,
  jobId,
  onInspectEvent,
}: { tool: ToolActivityItem; number: number; folded: boolean } & CallActions) {
  const t = useT();
  const call =
    event.input === undefined
      ? event.detail
      : typeof event.input === 'string'
        ? event.input
        : JSON.stringify(event.input, null, 2);
  return (
    <section className="space-y-2 border-b border-gray-200 pb-3 last:border-b-0 last:pb-0 dark:border-gray-700">
      <p className="flex min-w-0 items-center gap-1.5 text-xs font-medium text-gray-700 dark:text-gray-300">
        <ToolIcon tool={event.tool} />
        <span className="shrink-0">{t('transcript.callNumber', { tool: event.tool, number })}</span>
        {event.parentToolUseId ? <SubagentMark owner={event.parentToolUseId} /> : null}
        {/* A folded call has no chip: what it ran on, and the way to inspect it, are here. */}
        {folded ? (
          <CallLabel
            event={event}
            label={toolSummary(event)}
            jobId={jobId}
            onInspectEvent={onInspectEvent}
          />
        ) : null}
      </p>
      <p className="text-xs text-gray-500 dark:text-gray-400">{t('transcript.call')}</p>
      <pre className="max-h-72 overflow-auto whitespace-pre-wrap rounded-md bg-gray-100 px-3 py-2.5 font-mono text-xs leading-relaxed text-gray-700 dark:bg-gray-900 dark:text-gray-300">
        {call}
      </pre>
      <p className="text-xs text-gray-500 dark:text-gray-400">{t('transcript.result')}</p>
      {event.output !== undefined ? (
        <pre
          className={`max-h-72 overflow-auto whitespace-pre-wrap rounded-md px-3 py-2.5 font-mono text-xs leading-relaxed ${
            event.outputIsError ? 'bg-red-950 text-red-100' : 'bg-gray-950 text-gray-200'
          }`}
        >
          {event.output.join('\n') || t('transcript.noOutputText')}
        </pre>
      ) : (
        <p className="text-xs text-muted">
          {event.resultState && event.resultState !== 'waiting'
            ? toolResultLabel(event, t)
            : t('transcript.waitingResult')}
        </p>
      )}
    </section>
  );
}

function ToolCallRunBody({
  tools,
  presentation,
  jobId,
  onInspectEvent,
}: { tools: ToolActivityItem[]; presentation?: TranscriptPresentation } & CallActions) {
  const t = useT();
  const detailsId = useId();
  const [expanded, setExpanded] = useToolDisclosure(
    `tools:${tools[0]?.blockKey ?? detailsId}`,
    presentation,
  );
  const calls = tools.length === 1 ? 'one' : 'other';
  const chips = toolChips(tools);
  const folded = new Set(chips.flatMap((chip) => (chip.kind === 'subagents' ? chip.calls : [])));

  return (
    // A run of subagents' calls alone sits under the main agent's own work.
    <div
      className={`my-1 min-w-0 ${tools.every(({ event }) => event.parentToolUseId) ? 'ml-4' : ''}`}
    >
      <div className="flex min-w-0 items-center gap-2 py-1 text-xs text-gray-500 dark:text-gray-400">
        <ul
          role="list"
          aria-label={t('transcript.calls')}
          tabIndex={0}
          className="flex min-w-0 flex-1 flex-nowrap items-center gap-1.5 overflow-x-auto rounded-md focus-visible:outline-crimson"
        >
          {chips.map((chip, index) =>
            chip.kind === 'call' ? (
              <CallChip
                key={chip.tool.blockKey ?? index}
                tool={chip.tool}
                {...{ presentation, jobId, onInspectEvent }}
              />
            ) : (
              <SubagentCallsChip key={chip.calls[0].blockKey ?? index} calls={chip.calls} />
            ),
          )}
        </ul>
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={detailsId}
          onClick={() => setExpanded((value) => !value)}
          className="inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-1 text-[11px] transition-colors hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-crimson dark:hover:bg-white/10 dark:hover:text-gray-100"
        >
          <Chevron className={`transition-transform ${expanded ? 'rotate-90' : ''}`} />
          {t(expanded ? `transcript.hideCalls.${calls}` : `transcript.showCalls.${calls}`)}
        </button>
      </div>
      <div
        id={detailsId}
        hidden={!expanded}
        className="mt-1 space-y-3 rounded-lg border border-gray-200 bg-gray-50 px-3 py-2.5 dark:border-gray-700 dark:bg-gray-800"
      >
        {expanded &&
          tools.map((tool, index) => (
            <CallDetails
              key={tool.blockKey ?? index}
              tool={tool}
              number={index + 1}
              folded={folded.has(tool)}
              {...{ jobId, onInspectEvent }}
            />
          ))}
      </div>
    </div>
  );
}

// A run is drawn again only when one of its calls changed: a running turn draws
// its list for every streamed event, and most of its runs are as they were.
export const ToolCallRun = memo(
  ToolCallRunBody,
  (previous, next) =>
    previous.presentation === next.presentation &&
    previous.jobId === next.jobId &&
    previous.onInspectEvent === next.onInspectEvent &&
    previous.tools.length === next.tools.length &&
    previous.tools.every(
      (tool, index) =>
        tool.event === next.tools[index].event && tool.blockKey === next.tools[index].blockKey,
    ),
);
