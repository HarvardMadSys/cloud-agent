'use client';

// A conversation's Context view. One selection links the trend, the browser and the events; each of
// them opens its step in the trajectory, or its turn when the step has not been read. It uses the
// page's one read of the data (see `threadContextData`).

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
import { PanelLoading } from '../PanelLoading';
import { useThreadStats } from '../conversation/useThreadStats';
import { LedgerUsage, useRunUsage } from '../conversation/LedgerUsage';
import type { OpenPoint, OpenTurn } from './ContextSections';
import { useLateLine, useLateSections } from './lateContent';
import { useThreadContextData } from './threadContextData';
import '@/lib/i18n/dictionaries/context';
import '@/lib/i18n/dictionaries/commandExecutions';
import '@/lib/i18n/dictionaries/contextParity';
import '@/lib/i18n/dictionaries/files';
import '@/lib/i18n/dictionaries/contextDashboard';
import '@/lib/i18n/dictionaries/contextRequest';

/**
 * A revision of the recorded history, for the File Activity read. It includes the last turn's
 * state: a turn's row exists from its start, so its end changes no count.
 */
export function settledRevision({ turns, requests }: ThreadContextApi): string {
  const last = turns.at(-1);
  return [turns.length, last?.state, last?.requests, requests.at(-1)?.seq].join(':');
}

export function ContextView({
  job,
  onOpenPoint,
  onOpenTurn,
}: {
  job: Pick<AgentJob, 'id' | 'threadId' | 'state' | 'conversationState'> &
    Partial<Pick<AgentJob, 'turnNo' | 'archivedAt' | 'nativeState' | 'contextStatus'>>;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { key, view, missing, error, retry } = useThreadContextData();
  const { stats, status: statsStatus } = useThreadStats(job);
  const [selection, setSelection] = useState<{ key: string; index: number } | null>(null);
  const trendRef = useRef<HTMLDivElement>(null);
  const sections = useLateSections<HTMLDivElement>(view !== null);

  if (!view) return <ContextState missing={missing} error={error} retry={retry} />;
  const nowMs = Date.parse(view.generated_at);
  const active = view.latest?.turn_active === true;
  const points = view.requests;
  // A selection belongs to the conversation it was made in.
  const selected = selection?.key === key ? selection.index : null;
  const setSelected = (index: number) => setSelection({ key, index });
  const point = points.find((candidate) => candidate.index === selected) ?? points.at(-1) ?? null;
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
        runUsage={<RunUsageLine turnNo={job.turnNo} />}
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
          revision={settledRevision(view)}
          active={active}
        />
        <CommandExecutions
          key={`commands:${key}`}
          jobId={job.id}
          conversationKey={key}
          active={active}
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
        />
      </Diagnostics>
    </div>
  );
}

/** The run's own usage, once it is read. Without any, it takes no place in the grid. */
function RunUsageLine({ turnNo }: { turnNo: number | undefined }) {
  const line = useLateLine<HTMLDivElement>();
  return (
    <div ref={line} className="empty:hidden">
      <LedgerUsage usage={useRunUsage()} turnNo={turnNo} />
    </div>
  );
}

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
          className="ui-button ui-button-secondary mt-3 [@media(pointer:coarse)]:min-h-11"
        >
          {t('context.retry')}
        </button>
      </div>
    );
  }
  if (missing) return <p className="p-4 text-sm text-secondary">{t('context.notFound')}</p>;
  return <PanelLoading label="context.loading" />;
}
