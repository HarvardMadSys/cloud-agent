'use client';

import { useEffect, useRef } from 'react';
import toast from 'react-hot-toast';

import { showActionToast } from '@/components/ui/ActionToast';
import { useConfirm } from '@/components/ui/useConfirm';
import {
  drainAgentRunnerHost,
  forgetAgentRunnerHost,
  setActiveAgentRunnerHost,
  setAgentRunnerHostSettings,
  setAgentRunnerHostSlots,
  undrainAgentRunnerHost,
  type AgentRunnerHost,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';

import { ADMIN_CONFIRM } from '../shared';
import type { RunnerPool } from './useRunnerPool';

/** The toast that says where new sandboxes start. */
const START_HERE = 'start-new-sandboxes';

/**
 * What an administrator does to a host of the pool. An action whose effect shows on the page by
 * itself leaves no notice. Draw `confirmation` with the page.
 */
export function useHostActions({ pool, servers, run, load }: RunnerPool) {
  const { confirm, confirmation } = useConfirm(ADMIN_CONFIRM);
  /** Whether the way back from `startHere` may be on the screen: this page says why it failed. */
  const undo = useRef(false);
  useEffect(
    () => () => {
      if (undo.current) toast.dismiss(START_HERE);
    },
    [],
  );

  const pin = (host: string | null) =>
    run(
      () => setActiveAgentRunnerHost(host),
      host
        ? `New chats now go to ${servers.find((server) => server.host?.host === host)?.name ?? host}. Existing retained chats stay on their owning hosts.`
        : 'New chats are assigned automatically. Existing retained chats stay on their owning hosts.',
    );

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

  const forget = async (host: string) => {
    const agreed = await confirm({
      title: 'Forget server',
      danger: true,
      confirmLabel: 'Forget',
      children:
        `Forget the management record for ${host}? This leaves the machine and its files intact. ` +
        'Retained sandboxes, running work, placement references, or managed cloud resources block this action.',
    });
    if (!agreed) return;
    run(
      () => forgetAgentRunnerHost(host),
      `Forgot ${host}. The machine and its files were not deleted.`,
    );
  };

  return {
    confirmation,
    pin,
    startHere,
    pause: (hosts: AgentRunnerHost[]) => forEach(hosts, drainAgentRunnerHost),
    /** Also cancels a removal. */
    resume: (hosts: AgentRunnerHost[]) => forEach(hosts, undrainAgentRunnerHost),
    forget: (host: string) => void forget(host),
    setSlots: (host: string, slots: number) =>
      run(() => setAgentRunnerHostSlots(host, slots), null),
    setSetting: (host: string, key: string, value: number | null) =>
      run(() => setAgentRunnerHostSettings(host, { [key]: value }), null),
  };
}

export type HostActions = ReturnType<typeof useHostActions>;
