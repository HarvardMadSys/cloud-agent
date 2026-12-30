'use client';

import { useEffect, useRef } from 'react';
import toast from 'react-hot-toast';

import { showActionToast } from '@/components/ui/ActionToast';
import {
  drainAgentRunnerHost,
  setActiveAgentRunnerHost,
  setAgentRunnerHostSettings,
  setAgentRunnerHostSlots,
  undrainAgentRunnerHost,
  type AgentRunnerHost,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';

import type { RunnerPool } from './useRunnerPool';

/** The toast that says where new sandboxes start. */
const START_HERE = 'start-new-sandboxes';

/**
 * What an administrator does to a host of the pool. An action whose effect shows on the page by
 * itself leaves no notice.
 */
export function useHostActions({ pool, servers, run, load }: RunnerPool) {
  /** Whether the way back from `startHere` may be on the screen: this page says why it failed. */
  const undo = useRef(false);
  useEffect(
    () => () => {
      if (undo.current) toast.dismiss(START_HERE);
    },
    [],
  );

  const pin = (host: string | null) => {
    const chosen = servers.find(({ members }) => members.some((member) => member.host === host));
    run(
      () => setActiveAgentRunnerHost(host),
      `New sandboxes start on ${host ? (chosen?.name ?? host) : 'any server'}. Existing ones stay on their server.`,
    );
  };

  /** The same from the server's own page, with the way back. */
  const startHere = (host: string, name: string) => {
    const before = pool?.activeHost ?? null;
    run(
      () => setActiveAgentRunnerHost(host),
      null,
      () => {
        undo.current = true;
        showActionToast({
          id: START_HERE,
          message: `New sandboxes start on ${name}`,
          action: {
            label: 'Undo',
            run: () => run(() => setActiveAgentRunnerHost(before), null),
          },
        });
      },
    );
  };

  /** The same for each of the hosts, in turn. */
  const forEach = (
    [first, ...rest]: AgentRunnerHost[],
    act: (host: string) => Promise<AgentRunnerHostPool>,
  ) => {
    if (!first) return void load(true);
    run(async () => {
      let answer: AgentRunnerHostPool | null = null;
      try {
        answer = await act(first.host);
        for (const { host } of rest) answer = await act(host);
        return answer;
      } catch (e) {
        // What was done before the refusal shows as well.
        if (answer) void load(true);
        throw e;
      }
    }, null);
  };

  return {
    pin,
    startHere,
    pause: (hosts: AgentRunnerHost[]) => forEach(hosts, drainAgentRunnerHost),
    /** Also cancels a removal. */
    resume: (hosts: AgentRunnerHost[]) => forEach(hosts, undrainAgentRunnerHost),
    setSlots: (host: string, slots: number) =>
      run(() => setAgentRunnerHostSlots(host, slots), null),
    setSetting: (host: string, key: string, value: number | null) =>
      run(() => setAgentRunnerHostSettings(host, { [key]: value }), null),
  };
}

export type HostActions = ReturnType<typeof useHostActions>;
