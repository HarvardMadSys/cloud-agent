'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import type { AgentHostCapacityHistory, AgentRunnerHost, CapacityRange } from '@/lib/api/admin';
import { getAgentRunnerHostCapacityHistory } from '@/lib/api/admin';
import { awaitsRead, startRead, usePoll } from '@/lib/usePoll';
import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from '../shared';
import type { HostGroupCapacity } from './capacity';
import { curveSource, curveSourceHosts, type serverInventory } from './format';
import { POOL_REFRESH_MS } from './useRunnerPool';

interface HistoryTarget {
  host: string;
  epoch: string | null;
  range: CapacityRange;
}

function sameTarget(a: HistoryTarget | null, b: HistoryTarget | null): boolean {
  return (
    a !== null && b !== null && a.host === b.host && a.epoch === b.epoch && a.range === b.range
  );
}

/** Which host's curve is shown, and the enrollment it had when it was chosen. */
interface Choice {
  server: string;
  host: string | null;
  epoch: string | null;
}

type Server = ReturnType<typeof serverInventory>[number];

/** Which host's curve is shown, until the administrator picks another. */
function useCurveSource(server: Server | undefined, facts: HostGroupCapacity | null) {
  const [choice, setChoice] = useState<Choice | null>(null);
  // Every live enrollment behind this physical name is a candidate curve: a server that reports as
  // one can be several deployments, and only the administrator knows which one they came to see.
  const members = server?.members ?? [];
  const opening = () =>
    curveSource(members, facts?.source?.host ?? null, server?.host?.host ?? null);
  // Pinned as the server is opened. Computed again on every poll, the curve would follow whichever
  // enrollment happened to report last, and two deployments would swap the chart under the reader.
  // The first one is pinned also when nothing was measured yet, so that another one's first report
  // does not take the chart.
  if (server !== undefined && choice?.server !== server.name) {
    const opened = opening();
    setChoice({
      server: server.name,
      host: opened?.host ?? null,
      epoch: opened?.capacity_epoch ?? null,
    });
  }
  const offered = curveSourceHosts(members);
  const source: AgentRunnerHost | null =
    offered.find((member) => member.host === choice?.host) ?? opening();
  const pinned = choice !== null && choice.host === source?.host ? choice.epoch : null;
  return {
    host: source?.host ?? null,
    epoch: source?.capacity_epoch ?? null,
    offered: offered.map((member) => member.host),
    /** The host enrolled again while its curve was on the page. */
    restarted:
      pinned !== null && source?.capacity_epoch != null && source.capacity_epoch !== pinned,
    /** Takes the enrollment with it: another host is not a host that enrolled again. */
    choose: (host: string) => {
      if (server === undefined) return;
      const member = members.find((item) => item.host === host);
      setChoice({ server: server.name, host, epoch: member?.capacity_epoch ?? null });
    },
  };
}

/**
 * The load of one physical server over time, read while `shown`. A response is drawn only under the
 * host, enrollment and range it was requested for.
 */
export function useCapacityHistory({
  server,
  facts,
  shown,
  onDenied,
}: {
  server: Server | undefined;
  /** Its latest readings; the curve opens on the host they came from. */
  facts: HostGroupCapacity | null;
  shown: boolean;
  onDenied: () => void;
}) {
  const { host, epoch, offered, restarted, choose } = useCurveSource(server, facts);
  const [range, setRange] = useState<CapacityRange>('1h');
  const [history, setHistory] = useState<{
    key: HistoryTarget;
    data: AgentHostCapacityHistory;
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef<AbortController | null>(null);
  const target = useRef<HistoryTarget | null>(null);
  /** What the curves on the page are of. */
  const drawn = useRef<HistoryTarget | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const wanted: HistoryTarget | null = host === null ? null : { host, epoch, range };

  const load = useCallback(
    async (background = false) => {
      const requested = target.current;
      if (requested === null) return;
      request.current?.abort();
      const controller = startRead();
      request.current = controller;
      if (!background) setLoading(true);
      setError(null);
      try {
        const data = await getAgentRunnerHostCapacityHistory(
          requested.host,
          requested.range,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        // A late response that no longer matches what is open (another server, another range or a
        // new enrollment) is discarded rather than drawn under a new title.
        if (
          !sameTarget(target.current, requested) ||
          data.host !== requested.host ||
          data.capacity_epoch !== requested.epoch
        )
          return;
        drawn.current = requested;
        setHistory({ key: requested, data });
      } catch (e) {
        if (controller.signal.aborted) return;
        if (accessDenied(e)) onDenied();
        else setError(getErrorMessage(e));
      } finally {
        // One that a later read replaced leaves the loading state to it.
        if (request.current === controller) {
          request.current = null;
          setLoading(false);
        }
      }
    },
    [onDenied],
  );

  useEffect(() => {
    target.current = host === null ? null : { host, epoch, range };
    if (host === null) request.current?.abort();
    else if (shown) void load(sameTarget(drawn.current, target.current));
  }, [host, epoch, range, shown, load]);

  usePoll(
    () => (awaitsRead(request.current) ? undefined : load(true)),
    host === null || !shown ? null : POOL_REFRESH_MS,
    { everyReturn: true },
  );

  return {
    source: host,
    sources: offered,
    onSourceChange: choose,
    range,
    onRangeChange: setRange,
    history: sameTarget(history?.key ?? null, wanted) ? (history?.data ?? null) : null,
    loading,
    error,
    onRetry: () => void load(),
    restarted,
  };
}
