'use client';

// A conversation's Context view, top to bottom: a line of counts, what the
// agent sees now (the latest request's parts) and the trend of every request
// beside the browser of what the selected one carried, the latest run's
// reported tokens (Chat leaves them here rather than under every answer), the
// conversation's tokens and time, and, folded under Diagnostics, the context
// events (compactions among them), what the agent read and wrote, and the
// commands it ran. One selection links the trend, the browser and the
// events; each request, compaction and event opens its step in the trajectory,
// or its turn when the step has not been read into this page.
//
// It is the conversation's main Context tab, beside Chat and Trajectory, and
// what `/context` opens; both use the page's one read of the data (see
// `threadContextData`).

import { useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import type { AgentJob } from '../types';
import type { ThreadContextApi } from '@/lib/api/agents';
import { say, type Message } from '@/lib/i18n/translate';
import { CommandExecutions } from './commands/CommandExecutions';
import { ContextEvents } from './ContextEvents';
import { ContextOverview } from './ContextOverview';
import { Diagnostics } from './Diagnostics';
import { FileActivity } from './FileActivity';
import { ContextDashboard } from './dashboard/ContextDashboard';
import { useThreadStats } from '../conversation/useThreadStats';
import { LedgerUsage, useRunUsage } from '../conversation/LedgerUsage';
import type { OpenPoint, OpenTurn } from './ContextSections';
import { useLateSections } from './lateContent';
import {
  ThreadContextProvider,
  useHasThreadContextStore,
  useThreadContextData,
} from './threadContextData';

type ContextViewProps = {
  job: Pick<AgentJob, 'id' | 'threadId' | 'state' | 'conversationState'> &
    Partial<Pick<AgentJob, 'turnNo' | 'archivedAt' | 'nativeState' | 'contextStatus'>>;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
};

export function ContextView(props: ContextViewProps) {
  // The page provides the shared data; a view on its own reads its own.
  if (useHasThreadContextStore()) return <ContextViewBody {...props} />;
  return (
    <ThreadContextProvider job={props.job}>
      <ContextViewBody {...props} />
    </ThreadContextProvider>
  );
}

/**
 * A revision of the conversation's recorded history, for the File Activity read.
 *
 * It must move when a turn ends, whatever its outcome: the turn row exists
 * from the start, so its count does not change at settlement, and a revision
 * that only noticed success would leave a failed or cancelled turn's pending
 * file actions pending until something else changed. The last turn's state
 * (running or terminal) and its recorded request count are part of the value,
 * together with the newest request's sequence.
 */
export function settledRevision(view: ThreadContextApi): number {
  const last = view.turns[view.turns.length - 1];
  const seq = view.requests.length > 0 ? view.requests[view.requests.length - 1].seq : 0;
  const terminal = last !== undefined && last.state !== null && last.state !== 'running';
  return (
    view.turns.length * 1_000_000 +
    (last?.requests ?? 0) * 1_000 +
    seq +
    (terminal ? 500_000_000 : 0) +
    // A stable per-state component, so failed -> cancelled -> succeeded each
    // change the revision on its own.
    stateCode(last?.state)
  );
}

/** A small stable number per terminal turn state, so each transition differs. */
const STATE_CODES: Record<string, number> = {
  running: 0,
  succeeded: 100_000,
  failed: 200_000,
  cancelled: 300_000,
  stopped: 400_000,
};

function stateCode(state: string | null | undefined): number {
  if (state === null || state === undefined) return 50_000;
  return STATE_CODES[state] ?? 50_000;
}

function ContextViewBody({ job, onOpenPoint, onOpenTurn }: ContextViewProps) {
  const { key, view, missing, error, retry } = useThreadContextData(true);
  // The tokens the agents reported, summed: the same totals as each turn's usage line.
  const { stats, status: statsStatus } = useThreadStats(job);
  // The latest run's own tokens, from the page's read of them, named by its run.
  const runUsage = useRunUsage();
  const [selection, setSelection] = useState<{ key: string; index: number } | null>(null);
  const trendRef = useRef<HTMLDivElement>(null);
  const sections = useLateSections<HTMLDivElement>(view !== null);

  if (!view) return <ContextState missing={missing} error={error} retry={retry} />;
  const nowMs = Date.parse(view.generated_at);
  const points = view.requests;
  // A selection belongs to the conversation it was made in.
  const selected = selection?.key === key ? selection.index : null;
  const setSelected = (index: number) => setSelection({ key, index });
  const point =
    points.find((candidate) => candidate.index === selected) ?? points[points.length - 1] ?? null;
  // An event picked far below the trend brings the trend into view.
  const showInTrend = (index: number) => {
    setSelected(index);
    trendRef.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  };
  return (
    <div ref={sections} className="mx-auto grid w-full max-w-6xl gap-6 pb-8">
      <ContextOverview view={view} />
      <ContextDashboard
        job={job}
        conversationKey={key}
        view={view}
        runUsage={runUsage ? <LedgerUsage usage={runUsage} turnNo={job.turnNo} /> : null}
        stats={stats}
        statsStatus={statsStatus}
        nowMs={nowMs}
        selected={point?.index ?? null}
        onSelect={setSelected}
        onOpenPoint={onOpenPoint}
        onOpenTurn={onOpenTurn}
        trendRef={trendRef}
      />
      <Diagnostics>
        <ContextEvents
          key={key}
          view={view}
          nowMs={nowMs}
          onOpenPoint={onOpenPoint}
          onSelect={showInTrend}
        />
        <FileActivity
          key={`files:${key}`}
          jobId={job.id}
          conversationKey={key}
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
          // The Context view's own read already refreshes while a turn runs; a
          // settled read bumps this, so the section re-reads without a poll of
          // its own touching the conversation.
          refreshTick={settledRevision(view)}
          active={view.latest?.turn_active === true}
        />
        <CommandExecutions
          key={`commands:${key}`}
          jobId={job.id}
          conversationKey={key}
          active={Boolean(view.latest?.turn_active)}
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
        />
      </Diagnostics>
    </div>
  );
}

/** Not drawn yet: still loading, absent, or failed with a way to retry. */
function ContextState({
  missing,
  error,
  retry,
}: {
  missing: boolean;
  error: Message | null;
  retry: () => void;
}) {
  const { t } = useLocale();
  if (error) {
    const heading = t('context.loadError');
    // A failure with no words of its own says the heading's sentence: say it once.
    const detail = say(t, error);
    return (
      <div role="alert" className="ui-card p-4 text-sm">
        <p className="text-foreground">{heading}</p>
        {detail === heading ? null : <p className="mt-1 text-xs text-secondary">{detail}</p>}
        <button
          type="button"
          onClick={retry}
          className="ui-button ui-button-secondary mt-3 min-h-11"
        >
          {t('context.retry')}
        </button>
      </div>
    );
  }
  if (missing) return <p className="p-4 text-sm text-secondary">{t('context.notFound')}</p>;
  return (
    <p role="status" className="p-4 text-sm text-muted">
      {t('context.loading')}
    </p>
  );
}
