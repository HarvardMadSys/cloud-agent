'use client';

// A run of tool calls as the transcript draws it: its chips, and the toggle
// that shows each call's recorded input and result. A recorded task list or
// delegation draws as a card instead, where the presentation has room for one.

import { memo, useId } from 'react';

import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
import { startsSubagent } from './activityOverview';
import { Chevron, ToolIcon } from './activityIcons';
import { SubagentSwitch } from './SubagentSwitch';
import {
  CallOutcomeMark,
  ToolCallChip,
  callDuration,
  toolResultLabel,
  type InspectTranscriptEvent,
  type ToolUseEvent,
} from './ToolCallChip';
import { ToolActivityDetails } from './ToolActivityDetails';
import { ToolChipList } from './ToolChipList';
import { parseToolActivity } from './toolActivity';
import { toolKind, toolNeedsAttention, toolSummary } from './toolSummary';
import { useToolDisclosure } from './transcriptDisclosure';
import type { TranscriptPresentation } from './transcriptPresentation';

export type ToolActivityItem = {
  event: ToolUseEvent;
  blockKey?: string;
};

/** A recorded task or delegation card's heading, and the name of its region. */
const ACTIVITY_CARDS = {
  tasks: { heading: 'activityWindow.tasks', region: 'toolActivity.taskActivity' },
  delegation: { heading: 'subagent.badge', region: 'subagent.activity' },
} as const satisfies Record<string, { heading: TranslationKey; region: TranslationKey }>;

/** A card's raw call and result, read and drawn only while its disclosure is open. */
function CardCallDetails({
  event,
  expanded,
  onExpandedChange,
}: {
  event: ToolUseEvent;
  expanded: boolean;
  onExpandedChange: (expanded: boolean) => void;
}) {
  const t = useT();
  return (
    <details
      className="group"
      open={expanded}
      onToggle={(toggle) => onExpandedChange(toggle.currentTarget.open)}
    >
      <summary className="cursor-pointer text-xs text-gray-500 dark:text-gray-400">
        {t('transcript.callDetails')}
      </summary>
      {expanded ? (
        <>
          <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md bg-gray-950 p-3 font-mono text-xs text-gray-200">
            {event.input === undefined ? event.detail : JSON.stringify(event.input, null, 2)}
          </pre>
          {event.output !== undefined ? (
            <pre
              className={`mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md p-3 font-mono text-xs ${event.outputIsError ? 'bg-red-950 text-red-100' : 'bg-gray-950 text-gray-200'}`}
            >
              {event.output.join('\n')}
            </pre>
          ) : null}
        </>
      ) : null}
    </details>
  );
}

function RichToolActivityView({
  event,
  blockKey,
  presentation,
  jobId,
  onInspectEvent,
}: {
  event: ToolUseEvent;
  blockKey?: string;
  presentation?: TranscriptPresentation;
  jobId?: string;
  onInspectEvent?: InspectTranscriptEvent;
}) {
  const t = useT();
  const disclosureId = useId();
  const [detailsExpanded, setDetailsExpanded] = useToolDisclosure(
    `call:${blockKey ?? disclosureId}`,
    presentation,
  );
  const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
  const resultLabel = toolResultLabel(event, t);
  if (activity && presentation !== 'compact') {
    const card = ACTIVITY_CARDS[activity.kind];
    const delegation = activity.kind === 'delegation';
    return (
      <section
        data-block-key={blockKey}
        aria-label={t(card.region)}
        className={`my-2 min-w-0 rounded-lg border bg-gray-50 dark:bg-gray-800 ${
          delegation
            ? 'border-violet-200 dark:border-violet-500/30'
            : 'border-gray-200 dark:border-gray-700'
        } ${event.parentToolUseId ? 'ml-4 border-l-2' : ''}`}
      >
        <div className="flex flex-wrap items-center gap-2 border-b border-gray-200 px-3 py-2 dark:border-gray-700">
          <ToolIcon
            kind={toolKind(event)}
            className={delegation ? 'text-violet-600 dark:text-violet-400' : undefined}
          />
          <span className="text-[13px] font-medium text-gray-700 dark:text-gray-300">
            {t(card.heading)}
          </span>
          {onInspectEvent && jobId ? (
            <button
              type="button"
              onClick={() => onInspectEvent(event, jobId)}
              aria-label={t('transcript.inspectTool', { summary: toolSummary(event) })}
              className="ui-focus-ring min-w-0 truncate rounded text-left text-xs text-gray-600 hover:text-gray-900 dark:text-gray-300 dark:hover:text-gray-100"
            >
              {toolSummary(event)}
            </button>
          ) : (
            <span className="break-all font-mono text-[11px] text-gray-500 dark:text-gray-400">
              {toolSummary(event)}
            </span>
          )}
          <span
            className={`ml-auto text-[11px] ${event.outputIsError || event.resultState === 'failed' ? 'text-red-700 dark:text-red-300' : 'text-gray-500 dark:text-gray-400'}`}
          >
            {resultLabel}
          </span>
          {delegation ? <SubagentSwitch event={event} jobId={jobId} /> : null}
        </div>
        <div className="space-y-1.5 px-3 py-2">
          <ToolActivityDetails
            activity={activity}
            output={event.output?.join('\n')}
            isError={event.outputIsError}
          />
          <CardCallDetails
            event={event}
            expanded={detailsExpanded}
            onExpandedChange={setDetailsExpanded}
          />
        </div>
      </section>
    );
  }
  return (
    <ToolActivity tools={[{ event, blockKey }]} {...{ presentation, jobId, onInspectEvent }} />
  );
}

// A row is drawn again only when its own props change: a running turn draws
// its list for every streamed event, and most of its rows are as they were.
export const RichToolActivity = memo(RichToolActivityView);

/** One call's recorded input and result, as the run's details show them. */
function CallDetails({ event, number }: { event: ToolUseEvent; number: number }) {
  const t = useT();
  const call =
    event.input === undefined
      ? event.detail
      : typeof event.input === 'string'
        ? event.input
        : JSON.stringify(event.input, null, 2);
  const duration = callDuration(event);
  return (
    <section className="space-y-2 border-b border-gray-200 pb-3 last:border-b-0 last:pb-0 dark:border-gray-700">
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs font-medium text-gray-700 dark:text-gray-300">
        <ToolIcon kind={toolKind(event)} />
        <span>{t('transcript.callNumber', { tool: event.tool, number })}</span>
        {duration ? (
          <span className="font-normal tabular-nums text-gray-500 dark:text-gray-400">
            {duration}
          </span>
        ) : null}
        {/* Without output, the result below says how the call ended. */}
        {event.output !== undefined ? (
          <span className="font-normal">
            <CallOutcomeMark event={event} />
          </span>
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

function ToolActivityBody({
  tools,
  presentation,
  jobId,
  onInspectEvent,
  nested = false,
}: {
  tools: ToolActivityItem[];
  presentation?: TranscriptPresentation;
  jobId?: string;
  onInspectEvent?: InspectTranscriptEvent;
  /** The calls of a subagent, drawn under the call that started it. */
  nested?: boolean;
}) {
  const t = useT();
  const detailsId = useId();
  const run = tools[0]?.blockKey ?? detailsId;
  const [expanded, setExpanded] = useToolDisclosure(`tools:${run}`, presentation);
  const [allChips, setAllChips] = useToolDisclosure(`chips:${run}`, presentation);
  const calls = tools.length === 1 ? 'one' : 'other';

  return (
    <div className={`my-1 min-w-0 ${!nested && tools[0]?.event.parentToolUseId ? 'ml-4' : ''}`}>
      {/* The chips wrap; a column too narrow for them and the toggle puts the toggle below. */}
      <div className="flex min-w-0 flex-wrap items-start gap-x-2 gap-y-1.5 py-1 text-xs text-gray-500 dark:text-gray-400">
        <ToolChipList
          items={tools}
          expanded={allChips}
          onExpandedChange={setAllChips}
          anchorsOf={({ blockKey }) => [blockKey]}
          pinned={({ event }) => startsSubagent(event) || toolNeedsAttention(event)}
          renderChip={({ event, blockKey }, index) => (
            <ToolCallChip
              key={blockKey ?? index}
              {...{ event, blockKey, presentation, jobId, onInspectEvent, nested }}
            />
          )}
        />
        <button
          type="button"
          aria-expanded={expanded}
          aria-controls={detailsId}
          onClick={() => setExpanded((value) => !value)}
          className="ml-auto inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-1 text-[11px] transition-colors hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-crimson dark:hover:bg-white/10 dark:hover:text-gray-100"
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
          tools.map(({ event, blockKey }, index) => (
            <CallDetails key={blockKey ?? index} event={event} number={index + 1} />
          ))}
      </div>
    </div>
  );
}

export const ToolActivity = memo(
  ToolActivityBody,
  (previous, next) =>
    previous.presentation === next.presentation &&
    previous.jobId === next.jobId &&
    previous.onInspectEvent === next.onInspectEvent &&
    previous.nested === next.nested &&
    previous.tools.length === next.tools.length &&
    previous.tools.every(
      (tool, index) =>
        tool.event === next.tools[index].event && tool.blockKey === next.tools[index].blockKey,
    ),
);
