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
import { CallLogEntry } from './CallLogEntry';
import {
  ToolCallChip,
  callFailed,
  toolResultLabel,
  type InspectTranscriptEvent,
  type ToolUseEvent,
} from './ToolCallChip';
import { ToolActivityDetails } from './ToolActivityDetails';
import { ToolChipList } from './ToolChipList';
import { isStopNotice } from './stopNotice';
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

/** A card's result block, but for its colours. */
const CARD_RESULT_BLOCK =
  'max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-md p-3 font-mono text-xs';

/**
 * A card's recorded result: its output, on red only when the call failed. A
 * result that is the runtime's message to the agent about a stop is no output
 * of the call's own; only the Detailed view shows it, under its own heading.
 * The run's details draw the same in their log (`CallLogEntry`).
 */
function RecordedResult({
  event,
  output,
  detailed,
}: {
  event: ToolUseEvent;
  output: string[];
  detailed: boolean;
}) {
  const t = useT();
  if (isStopNotice(event.resultState, event.outputIsError)) {
    return (
      <div className="space-y-2">
        <p className="text-xs text-secondary">{t('transcript.noOutputBeforeStop')}</p>
        {detailed ? (
          <>
            <p className="text-xs text-secondary">{t('transcript.agentNotice')}</p>
            <pre
              className={`${CARD_RESULT_BLOCK} bg-gray-100 text-gray-700 dark:bg-gray-900 dark:text-gray-300`}
            >
              {output.join('\n')}
            </pre>
          </>
        ) : null}
      </div>
    );
  }
  return (
    <pre
      className={`${CARD_RESULT_BLOCK} ${callFailed(event) ? 'bg-red-950 text-red-100' : 'bg-gray-950 text-gray-200'}`}
    >
      {output.join('\n') || t('transcript.noOutputText')}
    </pre>
  );
}

/** A card's raw call and result, read and drawn only while its disclosure is open. */
function CardCallDetails({
  event,
  expanded,
  onExpandedChange,
  arrive,
  detailed,
}: {
  event: ToolUseEvent;
  expanded: boolean;
  onExpandedChange: (expanded: boolean) => void;
  /** The reader opened it here, so what it shows arrives. */
  arrive: boolean;
  detailed: boolean;
}) {
  const t = useT();
  const arriving = arrive ? 'ui-arrive' : '';
  return (
    <details
      className="group/call"
      open={expanded}
      // A browser also reports the state a disclosure is drawn in, which is
      // no press of the reader's.
      onToggle={(toggle) => {
        if (toggle.currentTarget.open !== expanded) onExpandedChange(toggle.currentTarget.open);
      }}
    >
      <summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs text-secondary [&::-webkit-details-marker]:hidden">
        <Chevron className="transition-transform duration-snappy ease-spring-snappy group-open/call:rotate-90" />
        {t('transcript.callDetails')}
      </summary>
      {expanded ? (
        <>
          <pre
            className={`mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md bg-gray-950 p-3 font-mono text-xs text-gray-200 ${arriving}`}
          >
            {event.input === undefined ? event.detail : JSON.stringify(event.input, null, 2)}
          </pre>
          {event.output !== undefined ? (
            <div className={`mt-2 ${arriving}`}>
              <RecordedResult event={event} output={event.output} detailed={detailed} />
            </div>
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
  const [detailsExpanded, setDetailsExpanded, detailsArrive] = useToolDisclosure(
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
            <span className="break-all font-mono text-[12px] text-secondary">
              {toolSummary(event)}
            </span>
          )}
          <span
            className={`ml-auto text-[12px] ${callFailed(event) ? 'text-red-700 dark:text-red-300' : 'text-secondary'}`}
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
            arrive={detailsArrive}
            detailed={presentation === 'detailed'}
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
  const [expanded, setExpanded, arrive] = useToolDisclosure(`tools:${run}`, presentation);
  const [allChips, setAllChips] = useToolDisclosure(`chips:${run}`, presentation);
  const calls = tools.length === 1 ? 'one' : 'other';
  // A chip opens its call's input and result in Step details, so the Standard
  // and Compact transcripts have no toggle beside every row of chips. The
  // Detailed transcript lists the calls under their chips and keeps it, and so
  // does a run whose chips have nothing to open.
  const inspectable = Boolean(onInspectEvent && jobId);
  const toggle = !inspectable || presentation === 'detailed';

  return (
    <div
      data-glide-row=""
      className={`my-1 min-w-0 ${!nested && tools[0]?.event.parentToolUseId ? 'ml-4' : ''}`}
    >
      {/*
        The chips wrap, and the toggle follows the last of them. The list takes
        only the width its chips need, so a run whose chips fit on one row with
        the toggle has it beside them; one that does not puts it below them.
      */}
      <div className="flex min-w-0 flex-wrap items-start gap-x-2 gap-y-1.5 py-1 text-xs text-secondary">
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
        {toggle ? (
          <button
            type="button"
            aria-expanded={expanded}
            aria-controls={detailsId}
            onClick={() => setExpanded((value) => !value)}
            className="ui-press-wide inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-1 text-[12px] hover:bg-gray-100 hover:text-gray-900 focus-visible:outline-focus dark:hover:bg-white/10 dark:hover:text-gray-100"
          >
            <Chevron
              className={`transition-transform duration-snappy ease-spring-snappy ${expanded ? 'rotate-90' : ''}`}
            />
            {t(expanded ? `transcript.hideCalls.${calls}` : `transcript.showCalls.${calls}`)}
          </button>
        ) : null}
      </div>
      <div
        id={detailsId}
        hidden={!toggle || !expanded}
        className={`mt-1 divide-y divide-gray-100 rounded-lg border border-gray-200 bg-white px-3 py-1 dark:divide-gray-800 dark:border-gray-700 dark:bg-gray-900/60 ${
          arrive ? 'ui-arrive' : ''
        }`}
      >
        {toggle &&
          expanded &&
          tools.map(({ event, blockKey }, index) => (
            <CallLogEntry
              key={blockKey ?? index}
              event={event}
              number={index + 1}
              detailed={presentation === 'detailed'}
            />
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
