'use client';

// The Context dashboard: what the agent sees now (the selected request's window
// card) and the trend (with the selected request's strip) on the left, the
// browser on the right, then Token Stats and Timing Stats. The window card and
// the browser show the selected request from one read of its composition, and
// one ledger of it (`requestLedger`).
// The arrangement follows bowenliang123/dsh-context's Context tab (Apache-2.0,
// commit 32982aa6aa2c70fbda6b81281de98a72ea625001). It measures its own width,
// not the window's (the main area narrows when the workspace is open): two
// columns from 760 px (the ~850 px sidebar of the reference screenshot), the
// token and timing cards side by side from 600 px, one column below that.

import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';
import {
  getThreadContextTiming,
  type AgentThreadStatsApi,
  type ThreadContextApi,
  type ThreadTimingApi,
} from '@/lib/api/agents';
import { hasLostContext } from '../../conversationJob';
import type { ThreadStatsStatus } from '../../conversation/useThreadStats';
import { useMcpPermissionsDialog } from '../../mcp/McpPermissionsDialog';
import type { AgentJob } from '../../types';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { ContextBrowser } from './ContextBrowser';
import { ContextTrend } from './ContextTrend';
import { SelectedRequest } from './SelectedRequest';
import { TimingStats } from './TimingStats';
import { TokenStats } from './TokenStats';
import { useComposition, useCompositionCache } from './useComposition';
import { WindowCard } from './WindowCard';

export const TWO_COLUMNS_PX = 760;
export const TOP_PAIR_PX = 600;

/** The conversation shown, with what says whether it can still run. */
export type ContextJob = Pick<AgentJob, 'id'> &
  Partial<Pick<AgentJob, 'threadId' | 'archivedAt' | 'nativeState' | 'contextStatus'>>;

type DashboardLayout = 'wide' | 'medium' | 'narrow';

export function layoutFor(width: number): DashboardLayout {
  if (width >= TWO_COLUMNS_PX) return 'wide';
  if (width >= TOP_PAIR_PX) return 'medium';
  return 'narrow';
}

/** Timing is read when the dashboard shows and again when a turn settles, never polled. */
function useThreadTiming(jobId: string, conversationKey: string, settled: string) {
  const [state, setState] = useState<{ key: string; timing: ThreadTimingApi | null } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    getThreadContextTiming(jobId, controller.signal).then(
      (timing) => {
        if (!controller.signal.aborted) setState({ key: conversationKey, timing });
      },
      () => {
        if (!controller.signal.aborted) setState({ key: conversationKey, timing: null });
      },
    );
    return () => controller.abort();
  }, [jobId, conversationKey, settled]);
  const current = state?.key === conversationKey ? state : null;
  return { timing: current?.timing ?? null, loading: current === null };
}

export function ContextDashboard({
  job,
  conversationKey,
  view,
  runUsage = null,
  stats = null,
  statsStatus = 'ready',
  nowMs,
  selected,
  onSelect,
  onOpenPoint,
  onOpenTurn,
  trendRef,
}: {
  job: ContextJob;
  conversationKey: string;
  view: ThreadContextApi;
  /** The latest run's own tokens, a line over the conversation's totals. */
  runUsage?: ReactNode;
  /** The conversation's reported totals (`useThreadStats`); null until read. */
  stats?: AgentThreadStatsApi | null;
  /** Whether `stats` has been read (`useThreadStats`). */
  statsStatus?: ThreadStatsStatus;
  nowMs: number;
  selected: number | null;
  onSelect: (index: number) => void;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
  /** Where the trend is, for what selects a request from further down. */
  trendRef?: RefObject<HTMLDivElement>;
}) {
  const jobId = job.id;
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = ref.current;
    if (!element || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const layout = layoutFor(width || TWO_COLUMNS_PX);
  const settled = `${view.turns.length}:${view.turns.at(-1)?.state ?? ''}`;
  const { timing, loading } = useThreadTiming(jobId, conversationKey, settled);
  const keys = view.category_keys;
  const point = view.requests.find((p) => p.index === selected) ?? view.requests.at(-1) ?? null;
  const compositions = useCompositionCache(conversationKey, view);
  const composition = useComposition(jobId, compositions, point);
  // Held here, so that neither a new request nor a change of layout closes the
  // dialog. An archived task and one whose session is lost take no message, so
  // a permission would change nothing there: the composer offers none either.
  const permissionsButton = useRef<HTMLButtonElement>(null);
  const permissions = useMcpPermissionsDialog(job, permissionsButton);
  const closed = Boolean(job.archivedAt) || hasLostContext(job);
  const totals = (
    <div className={layout === 'narrow' ? 'grid gap-8' : 'grid grid-cols-2 gap-x-12 gap-y-8'}>
      <TokenStats tokens={view.tokens} stats={stats} status={statsStatus} />
      <TimingStats timing={timing} loading={loading} />
    </div>
  );
  const windowCard = (
    <WindowCard
      permissions={closed ? undefined : permissions.open}
      permissionsButton={permissionsButton}
      point={point}
      latest={view.latest}
      composition={composition}
      nowMs={nowMs}
      onSelect={onSelect}
    />
  );
  const trend = (
    <div ref={trendRef} className="min-w-0 scroll-mt-3">
      <ContextTrend
        jobId={jobId}
        conversationKey={conversationKey}
        points={view.requests}
        keys={keys}
        selected={point?.index ?? null}
        onSelect={onSelect}
        footer={<SelectedRequest point={point} onOpenPoint={onOpenPoint} onOpenTurn={onOpenTurn} />}
      />
    </div>
  );
  const browser = (
    <ContextBrowser
      jobId={jobId}
      compositions={compositions}
      current={composition}
      points={view.requests}
      selected={point?.index ?? null}
      onSelect={onSelect}
      onOpenPoint={onOpenPoint}
      onOpenTurn={onOpenTurn}
    />
  );
  return (
    <div ref={ref} data-layout={layout} className="grid gap-8">
      {/* One tree for every layout: a card that moved to another parent would
          mount again, and lose its open notes and the focus in them. */}
      <div
        className={`grid gap-x-12 gap-y-8 ${layout === 'wide' ? 'grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)] items-start' : ''}`}
      >
        <div className="grid min-w-0 gap-8">
          {windowCard}
          {trend}
        </div>
        {browser}
      </div>
      {runUsage}
      {totals}
      {permissions.dialog}
    </div>
  );
}
