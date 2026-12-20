'use client';

// The subagent pane: the shown turn's subagents beside the conversation, one
// box each, so there are as many boxes as subagents. A box reads its subagent
// as Chat reads the main agent: its reasoning, its messages and its calls, a
// run of them folded to the latest two. While the pane shows them, the main
// conversation leaves those calls to it (`useSubagentPane`).

import { useId, useLayoutEffect, useRef, type CSSProperties } from 'react';

import { useT } from '@/components/providers';
import { Markdown } from '@/components/ui/Markdown';
import { Tooltip } from '@/components/ui/Tooltip';
import { PaneResizer } from '../PaneResizer';
import type { ResizablePane } from '../useResizablePane';
import type { AgentEvent } from '../types';
import { Chevron, ToolIcon } from './activityIcons';
import { subagentReturn, subagentStatus, type OverviewSubagent } from './activityOverview';
import { EventList, EventRow } from './ChatMessages';
import type { InspectTranscriptEvent } from './ToolCallChip';
import type { DelegationReply } from './toolActivity';
import { DelegationReplyDetails, Status, activityTitle } from './ToolActivityDetails';
import type { TranscriptPresentation } from './transcriptPresentation';
import { formatDuration } from '@/lib/metricFormat';

/** The element the pane is, which its toggle and resizer control. */
export const SUBAGENT_PANE_ID = 'job-subagent-pane';

/** A subagent's box: the subagent, and what it recorded. */
export interface SubagentRecord {
  agent: OverviewSubagent;
  events: AgentEvent[];
}

/** Slack for sub-pixel layout rounding when asking whether the end is reached. */
const END_EPSILON_PX = 2;

/**
 * A box's own scroller, which keeps the newest record in view while the reader
 * is at its end. A reader who scrolled up in one box is left where they are.
 * The reply the box shows counts as a record too: the main agent records it,
 * not the subagent, so it can arrive while the subagent's own records stay the
 * same array.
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
  presentation,
  current,
  onOpen,
  onInspectEvent,
}: {
  record: SubagentRecord;
  jobId: string;
  presentation?: TranscriptPresentation;
  /** Whether Chat is showing this subagent's own conversation. */
  current: boolean;
  onOpen: () => void;
  onInspectEvent?: InspectTranscriptEvent;
}) {
  const t = useT();
  const { agent, events } = record;
  const { activity } = agent;
  const title = activity.description ?? activityTitle(t, activity.title);
  const status = subagentStatus(agent);
  const duration = formatDuration(agent.sourceEvent.durationMs);
  // Its last message is what it returned; the reply is shown only when the
  // transcript did not record one, as in the subagent's own conversation.
  const answered = events.some((event) => event.kind === 'message');
  const returned = answered ? undefined : subagentReturn(agent);
  const calls = events.filter((event) => event.kind === 'tool_use').length;
  const body = useFollowEnd(events, returned);
  const titleId = useId();
  // An article, not a region: a box is one item of the pane's list, and the
  // subagent's own conversation in Chat is the region that carries its name.
  return (
    <article
      aria-labelledby={titleId}
      aria-current={current || undefined}
      className={`flex min-w-0 flex-col rounded-lg border bg-white dark:bg-gray-900 ${
        current
          ? 'border-crimson/50 dark:border-crimson-light/50'
          : 'border-gray-200 dark:border-white/10'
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
          <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-gray-500 dark:text-gray-400">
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
          <span className="shrink-0 text-[11px] font-medium text-crimson dark:text-crimson-light">
            {t('activityWindow.current')}
          </span>
        ) : (
          <button
            type="button"
            onClick={onOpen}
            aria-label={t('activityWindow.switch', { title })}
            title={t('activityWindow.switchTitle')}
            className="ui-focus-ring shrink-0 rounded-md p-1 text-muted transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/10 dark:hover:text-gray-200"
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
        className="max-h-80 min-h-0 overflow-y-auto px-3 py-2 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-crimson/40"
      >
        {activity.prompt ? (
          <details className="text-xs">
            <summary className="cursor-pointer text-gray-500 dark:text-gray-400">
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
          onInspectEvent={onInspectEvent}
          renderEvent={(event, _index, blockKey) => (
            <EventRow
              event={event}
              presentation={presentation}
              jobId={jobId}
              onInspectEvent={onInspectEvent}
              blockKey={blockKey}
            />
          )}
        />
        {returned ? (
          <div className="mt-2">
            <DelegationReplyDetails reply={returned} />
          </div>
        ) : null}
        {!answered && !returned && events.length === 0 ? (
          <p className="py-1 text-xs text-gray-500 dark:text-gray-400">{t('subagent.empty')}</p>
        ) : null}
      </div>
    </article>
  );
}

/** The pane, with the seam that sizes it. Drawn only while it shows. */
export function SubagentPane({
  pane,
  records,
  turnNo,
  jobId,
  presentation,
  openKey,
  onOpen,
  onClose,
  onInspectEvent,
}: {
  pane: ResizablePane;
  records: SubagentRecord[];
  turnNo: number;
  /** The turn that started them. */
  jobId: string;
  presentation?: TranscriptPresentation;
  /** The subagent Chat is showing, if it is one of these. */
  openKey: string | null;
  onOpen: (key: string) => void;
  onClose: () => void;
  onInspectEvent?: InspectTranscriptEvent;
}) {
  const t = useT();
  return (
    <>
      <PaneResizer pane={pane} label={t('subagentPane.resize')} controls={SUBAGENT_PANE_ID} />
      <aside
        id={SUBAGENT_PANE_ID}
        role="region"
        aria-label={t('subagentPane.region')}
        style={{ '--job-subagent-width': `${pane.width}px` } as CSSProperties}
        className="flex h-full min-h-0 w-[var(--job-subagent-width)] min-w-0 shrink-0 flex-col overflow-hidden bg-gray-50 dark:bg-gray-950"
      >
        <header className="flex shrink-0 items-center gap-2 border-b border-gray-200 px-4 py-2.5 dark:border-white/10">
          <h2 className="text-sm font-semibold text-gray-900 dark:text-gray-100">
            {t('subagentPane.title')}
          </h2>
          <span className="rounded bg-gray-200/70 px-1.5 py-0.5 text-[11px] tabular-nums text-gray-700 dark:bg-white/10 dark:text-gray-300">
            {records.length}
          </span>
          <span className="text-[11px] text-muted">
            {t('turnNavigation.turn', { turn: turnNo })}
          </span>
          <button
            type="button"
            onClick={onClose}
            aria-label={t('subagentPane.close')}
            className="ui-focus-ring ml-auto rounded-md p-1 text-muted transition-colors hover:bg-gray-100 hover:text-gray-700 dark:hover:bg-white/5 dark:hover:text-gray-200"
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
        {/* As many boxes as there are subagents; a wider pane sets them side by side. */}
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

function BoxesIcon() {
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

/** The header's way to the pane, which counts its boxes. Nothing while there is no pane to show. */
export function SubagentPaneToggle({
  count,
  open,
  onToggle,
}: {
  /** How many subagents the pane would show; 0 when it cannot show. */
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
        className={`ui-focus-ring inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg border px-2 text-[13px] font-medium tabular-nums transition-colors [@media(pointer:coarse)]:h-11 ${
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
