'use client';

// The shown turn's subagents beside the conversation, one box each. While the pane shows them, the
// main conversation leaves their calls to it (`useSubagentPane`).

import { DISCLOSURE_SUMMARY, DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { useId, useLayoutEffect, useRef, type CSSProperties } from 'react';

import { useT } from '@/components/providers';
import { Markdown } from '@/components/ui/Markdown';
import { Tooltip } from '@/components/ui/Tooltip';
import { PaneResizer } from '../PaneResizer';
import type { ResizablePane } from '../useResizablePane';
import type { AgentEvent, AgentJob } from '../types';
import { Chevron, ToolIcon } from './activityIcons';
import {
  subagentFinalMessage,
  subagentReturn,
  subagentStatus,
  type OverviewSubagent,
} from './activityOverview';
import { EventList } from './ChatMessages';
import type { InspectEvent } from './steps/types';
import { subagentNow } from './subagentNow';
import type { DelegationReply } from './toolActivity';
import { DelegationReplyDetails, Status, activityTitle } from './ToolActivityDetails';
import type { TranscriptPresentation } from './transcriptPresentation';
import { formatDuration } from '@/lib/metricFormat';

/** The element the pane is, which its toggle and resizer control. */
export const SUBAGENT_PANE_ID = 'job-subagent-pane';

export interface SubagentRecord {
  agent: OverviewSubagent;
  events: AgentEvent[];
}

/** Slack for sub-pixel layout rounding when asking whether the end is reached. */
const END_EPSILON_PX = 2;

/**
 * Keeps the newest record in view while the reader is at its end. The reply counts too: the main
 * agent records it, so it can arrive while the subagent's own records stay the same array.
 */
function useFollowEnd(events: readonly AgentEvent[], reply: DelegationReply | undefined) {
  const ref = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  useLayoutEffect(() => {
    const body = ref.current;
    if (!body) return undefined;
    const onScroll = () => {
      following.current = body.scrollHeight - body.scrollTop - body.clientHeight <= END_EPSILON_PX;
    };
    body.addEventListener('scroll', onScroll, { passive: true });
    return () => body.removeEventListener('scroll', onScroll);
  }, []);
  // Before paint, so a followed record never flashes in below the box's edge.
  useLayoutEffect(() => {
    const body = ref.current;
    if (body && following.current) body.scrollTop = body.scrollHeight;
  }, [events, reply?.state, reply?.status, reply?.text, reply?.truncated]);
  return ref;
}

function SubagentBox({
  record,
  jobId,
  job,
  presentation,
  current,
  onOpen,
  onInspectEvent,
}: {
  record: SubagentRecord;
  jobId: string;
  job?: AgentJob;
  presentation?: TranscriptPresentation;
  current: boolean;
  onOpen: () => void;
  onInspectEvent?: InspectEvent;
}) {
  const t = useT();
  const { agent, events } = record;
  const { activity } = agent;
  const title = activity.description ?? activityTitle(t, activity.title);
  const status = subagentStatus(agent);
  const duration = formatDuration(agent.sourceEvent.durationMs);
  // As in the subagent's own conversation, the reply is shown only when the transcript did not
  // record one.
  const answered = events.some((event) => event.kind === 'message');
  const returned = answered ? undefined : subagentReturn(agent);
  const calls = events.filter((event) => event.kind === 'tool_use').length;
  const body = useFollowEnd(events, returned);
  const now = subagentNow(agent, events, jobId, job);
  const titleId = useId();
  // An article, not a region: the subagent's own conversation in Chat is the region that carries
  // its name.
  return (
    <article
      aria-labelledby={titleId}
      aria-current={current || undefined}
      className={`flex min-w-0 flex-col rounded-lg border bg-white dark:bg-gray-900 ${
        current ? 'border-border-strong' : 'border-gray-200 dark:border-white/10'
      }`}
    >
      <header className="flex min-w-0 items-start gap-2 border-b border-gray-200 px-3 py-2 dark:border-white/10">
        <ToolIcon kind="subagent" className="mt-px text-violet-600 dark:text-violet-400" />
        <div className="min-w-0 flex-1">
          <h3
            id={titleId}
            className="break-words text-[13px] font-semibold text-gray-900 dark:text-gray-100"
          >
            {title}
          </h3>
          <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px] text-gray-500 dark:text-gray-400">
            {status ? <Status value={status} /> : null}
            {duration ? <span className="tabular-nums">{duration}</span> : null}
            {calls ? (
              <span className="tabular-nums">
                {t(calls === 1 ? 'subagent.calls.one' : 'subagent.calls.other', { count: calls })}
              </span>
            ) : null}
            {[activity.agentType, activity.model].map((value) =>
              value ? <span key={value}>{value}</span> : null,
            )}
          </p>
        </div>
        {current ? (
          <span className="shrink-0 text-[12px] font-medium text-foreground">
            {t('activityWindow.current')}
          </span>
        ) : (
          <button
            type="button"
            onClick={onOpen}
            aria-label={t('activityWindow.switch', { title })}
            title={t('activityWindow.switchTitle')}
            className="ui-focus-ring ui-press shrink-0 rounded-md p-1 text-muted hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/10 dark:hover:text-gray-200"
          >
            <Chevron />
          </button>
        )}
      </header>
      <div
        ref={body}
        role="group"
        aria-label={t('subagent.activity')}
        tabIndex={0}
        className="max-h-80 min-h-0 overflow-y-auto px-3 py-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-focus"
      >
        {activity.prompt ? (
          <details className="text-xs">
            <summary className={`${DISCLOSURE_SUMMARY} text-secondary`}>
              <DisclosureChevron />
              {t('subagent.instructions')}
            </summary>
            <div className="mt-1 text-gray-700 dark:text-gray-300">
              <Markdown text={activity.prompt} />
            </div>
          </details>
        ) : null}
        <EventList
          events={events}
          jobId={jobId}
          presentation={presentation}
          completed={status === 'completed'}
          live={now !== null}
          now={now}
          onInspectEvent={onInspectEvent}
          finalMessage={subagentFinalMessage(agent, events)}
        />
        {returned ? (
          <div className="mt-2">
            <DelegationReplyDetails reply={returned} />
          </div>
        ) : null}
        {!answered && !returned && events.length === 0 ? (
          <p className="py-1 text-xs text-secondary">{t('subagent.empty')}</p>
        ) : null}
      </div>
    </article>
  );
}

export function SubagentPane({
  pane,
  records,
  turnNo,
  jobId,
  job,
  presentation,
  openKey,
  onOpen,
  onClose,
  onInspectEvent,
}: {
  pane: ResizablePane;
  records: SubagentRecord[];
  turnNo: number;
  jobId: string;
  /** The conversation's newest turn, whose live attempt the subagents may be in. */
  job?: AgentJob;
  presentation?: TranscriptPresentation;
  openKey: string | null;
  onOpen: (key: string) => void;
  onClose: () => void;
  onInspectEvent?: InspectEvent;
}) {
  const t = useT();
  return (
    <>
      <PaneResizer pane={pane} label={t('subagentPane.resize')} controls={SUBAGENT_PANE_ID} />
      <aside
        id={SUBAGENT_PANE_ID}
        data-side-pane="subagents"
        role="region"
        aria-label={t('subagentPane.region')}
        style={{ '--job-subagent-width': `${pane.width}px` } as CSSProperties}
        className="flex h-full min-h-0 w-[var(--job-subagent-width)] min-w-0 shrink-0 flex-col overflow-hidden bg-gray-50 dark:bg-gray-950"
      >
        <header className="flex shrink-0 items-center gap-2 border-b border-gray-200 px-4 py-2.5 dark:border-white/10">
          <h2 className="text-sm font-semibold text-gray-900 dark:text-gray-100">
            {t('subagentPane.title')}
          </h2>
          <span className="rounded bg-gray-200/70 px-1.5 py-0.5 text-[12px] tabular-nums text-gray-700 dark:bg-white/10 dark:text-gray-300">
            {records.length}
          </span>
          <span className="text-[12px] text-muted">
            {t('turnNavigation.turn', { turn: turnNo })}
          </span>
          <button
            type="button"
            onClick={onClose}
            aria-label={t('subagentPane.close')}
            className="ui-focus-ring ui-press ml-auto rounded-md p-1 text-muted hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/5 dark:hover:text-gray-200"
          >
            <svg
              aria-hidden="true"
              className="h-4 w-4"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              strokeWidth={1.8}
            >
              <path strokeLinecap="round" d="m6 6 12 12M18 6 6 18" />
            </svg>
          </button>
        </header>
        <ul
          role="list"
          aria-label={t('subagentPane.list')}
          className="grid min-h-0 flex-1 grid-cols-[repeat(auto-fill,minmax(18rem,1fr))] content-start gap-3 overflow-y-auto p-3"
        >
          {records.map((record) => (
            <li key={record.agent.key} className="min-w-0">
              <SubagentBox
                record={record}
                jobId={jobId}
                job={job}
                presentation={presentation}
                current={record.agent.key === openKey}
                onOpen={() => onOpen(record.agent.key)}
                onInspectEvent={onInspectEvent}
              />
            </li>
          ))}
        </ul>
      </aside>
    </>
  );
}

export function BoxesIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={1.8}
    >
      <rect x="4" y="4" width="7" height="7" rx="1.5" />
      <rect x="13" y="4" width="7" height="7" rx="1.5" />
      <rect x="4" y="13" width="7" height="7" rx="1.5" />
      <rect x="13" y="13" width="7" height="7" rx="1.5" />
    </svg>
  );
}

/** Nothing while there is no pane to show. */
export function SubagentPaneToggle({
  count,
  open,
  onToggle,
}: {
  count: number;
  open: boolean;
  onToggle: () => void;
}) {
  const t = useT();
  if (count === 0) return null;
  const label = t(open ? 'subagentPane.hide' : 'subagentPane.show', { count });
  return (
    <Tooltip content={label}>
      <button
        type="button"
        onClick={onToggle}
        aria-label={label}
        aria-expanded={open}
        aria-controls={SUBAGENT_PANE_ID}
        className={`ui-focus-ring inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg border px-2 text-[13px] font-medium tabular-nums ui-press [@media(pointer:coarse)]:h-11 ${
          open
            ? 'border-gray-300 bg-gray-100 text-gray-900 dark:border-white/20 dark:bg-white/10 dark:text-gray-100'
            : 'border-gray-200 bg-white text-gray-500 hover:bg-gray-100 dark:border-white/10 dark:bg-gray-900 dark:text-gray-400 dark:hover:bg-white/5'
        }`}
      >
        <BoxesIcon />
        {count}
      </button>
    </Tooltip>
  );
}
