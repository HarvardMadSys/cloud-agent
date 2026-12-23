'use client';

// The Context dashboard: the selected request in its window, the conversation's figures, the trend
// beside the browser, then the token and timing cards. One selected request drives all of it. The
// arrangement began as bowenliang123/dsh-context's Context tab (Apache-2.0, commit
// 32982aa6aa2c70fbda6b81281de98a72ea625001). It measures its own width, not the window's, since the
// main area narrows when the workspace is open.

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
import { ContextOverview } from '../ContextOverview';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { ContextBrowser } from './ContextBrowser';
import { ContextTrend } from './ContextTrend';
import { LargestJumps } from './LargestJumps';
import type { OpenPart } from './PartsTable';
import { SelectedRequest } from './SelectedRequest';
import { TimingStats } from './TimingStats';
import { TokenStats } from './TokenStats';
import { useComposition, useCompositionCache } from './useComposition';
import { useCrossHighlight } from './useCrossHighlight';
import { useWidth } from './useWidth';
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
  runUsage,
  stats,
  statsStatus,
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
  /** The latest run's own tokens, a line under the conversation's totals. */
  runUsage: ReactNode;
  stats: AgentThreadStatsApi | null;
  statsStatus: ThreadStatsStatus;
  nowMs: number;
  selected: number | null;
  onSelect: (index: number) => void;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
  trendRef: RefObject<HTMLDivElement>;
}) {
  const jobId = job.id;
  const ref = useRef<HTMLDivElement>(null);
  const layout = layoutFor(useWidth(ref) || TWO_COLUMNS_PX);
  const settled = `${view.turns.length}:${view.turns.at(-1)?.state ?? ''}`;
  const { timing, loading } = useThreadTiming(jobId, conversationKey, settled);
  const point = view.requests.find((p) => p.index === selected) ?? view.requests.at(-1) ?? null;
  const compositions = useCompositionCache(conversationKey, view);
  const composition = useComposition(jobId, compositions, point);
  // Held here, so that neither a new request nor a change of layout closes the dialog. An archived
  // or lost task takes no message, so a permission would change nothing there.
  const permissionsButton = useRef<HTMLButtonElement>(null);
  const permissions = useMcpPermissionsDialog(job, permissionsButton);
  const closed = Boolean(job.archivedAt) || hasLostContext(job);
  // They act on what comes next, so only the latest request offers them.
  const settable = !closed && point !== null && point.index === view.latest?.point.index;
  const [part, setPart] = useState<OpenPart>({ key: null, asked: 0 });
  const linked = useRef<HTMLDivElement>(null);
  const highlight = useCrossHighlight(linked);
  const totals = (
    <div className={layout === 'narrow' ? 'grid gap-8' : `${PAIR} gap-y-8`}>
      <TokenStats tokens={view.tokens} stats={stats} status={statsStatus} footer={runUsage} />
      <TimingStats timing={timing} loading={loading} />
    </div>
  );
  const windowCard = (
    <WindowCard
      point={point}
      latest={view.latest}
      composition={composition}
      nowMs={nowMs}
      onSelect={onSelect}
      onPart={(key) => setPart(({ asked }) => ({ key, asked: asked + 1 }))}
    />
  );
  const trend = (
    <div ref={trendRef} className="min-w-0 scroll-mt-3">
      <ContextTrend
        jobId={jobId}
        conversationKey={conversationKey}
        points={view.requests}
        keys={view.category_keys}
        selected={point?.index ?? null}
        onSelect={onSelect}
        footer={
          <>
            <SelectedRequest point={point} onOpenPoint={onOpenPoint} onOpenTurn={onOpenTurn} />
            <LargestJumps
              points={view.requests}
              keys={view.category_keys}
              selected={point?.index ?? null}
              onSelect={onSelect}
            />
          </>
        }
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
      part={part}
      onPart={(key) => setPart(({ asked }) => ({ key, asked }))}
      permissions={
        settable && permissions.open
          ? { open: permissions.open, button: permissionsButton }
          : undefined
      }
      onOpenPoint={onOpenPoint}
      onOpenTurn={onOpenTurn}
    />
  );
  return (
    <div ref={ref} data-layout={layout} className="grid gap-8">
      <div
        ref={linked}
        {...highlight}
        className={`grid min-w-0 grid-cols-[minmax(0,1fr)] gap-8 ${highlight.className}`}
      >
        {windowCard}
        <ContextOverview view={view} />
        {/* One tree for every layout: a card that moved to another parent would
            mount again, and lose its open notes and the focus in them. */}
        <div className={`grid gap-y-8 ${layout === 'wide' ? `${PAIR} items-start` : ''}`}>
          {trend}
          {browser}
        </div>
      </div>
      {totals}
      {permissions.dialog}
    </div>
  );
}

/** Two cards side by side, on the same two columns wherever the view pairs them. */
const PAIR = 'grid grid-cols-[repeat(2,minmax(0,1fr))] gap-x-12';
