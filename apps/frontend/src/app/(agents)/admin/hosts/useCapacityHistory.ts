'use client';

import { useEffect, useRef, useState } from 'react';

import type { AgentRunnerHost, CapacityRange } from '@/lib/api/admin';
import { STALLED_READ_MS, usePoll } from '@/lib/usePoll';

import { useAdminView } from '../adminKept';
import { capacityHistory } from '../reads/servers';
import { useAdminRead } from '../useAdminRead';
import type { HostGroupCapacity } from './capacity';
import { curveSource, curveSourceHosts, type serverInventory } from './format';
import { POOL_REFRESH_MS } from './useRunnerPool';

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
  const view = useAdminView(capacityHistory, host ?? '', range, epoch);
  const [asked, setAsked] = useState({ times: 0, byHand: false });
  const ask = (byHand: boolean) => setAsked(({ times }) => ({ times: times + 1, byHand }));
  const { data, error, loading } = useAdminRead(
    view,
    asked.times,
    onDenied,
    host !== null && shown,
  );

  // An answer of another enrollment is not drawn under this one: the pool tells of that one next.
  const answer = data?.host === host && data?.capacity_epoch === epoch ? data : null;
  const [drawn, setDrawn] = useState({ view, history: answer });
  if (drawn.view !== view || (answer !== null && drawn.history !== answer))
    setDrawn({ view, history: answer });
  const history = drawn.view === view ? drawn.history : null;

  /** When the read under way was sent. */
  const sentAt = useRef<number | null>(null);
  useEffect(() => {
    sentAt.current = loading ? performance.now() : null;
  }, [loading, view, asked.times]);
  usePoll(
    () => {
      const waits = sentAt.current !== null && performance.now() - sentAt.current < STALLED_READ_MS;
      if (!waits) ask(false);
    },
    host === null || !shown ? null : POOL_REFRESH_MS,
    { everyReturn: true },
  );

  return {
    source: host,
    sources: offered,
    onSourceChange: choose,
    range,
    onRangeChange: setRange,
    history,
    /** A poll behind the curves is not told of. */
    loading: loading && (history === null || asked.byHand),
    error,
    onRetry: () => ask(true),
    restarted,
  };
}
