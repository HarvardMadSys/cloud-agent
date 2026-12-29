'use client';

import { useEffect, useRef } from 'react';
import toast from 'react-hot-toast';

import { showActionToast } from '@/components/ui/ActionToast';
import { useConfirm } from '@/components/ui/useConfirm';
import {
  drainAgentRunnerHost,
  forgetAgentRunnerHost,
  getAgentRunnerHosts,
  removeAgentRunnerHost,
  setActiveAgentRunnerHost,
  setAgentRunnerHostSettings,
  setAgentRunnerHostSlots,
  undrainAgentRunnerHost,
  type AgentRunnerHost,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';
import { APIError } from '@/lib/utils/errors';

import { ADMIN_CONFIRM, countOf } from '../shared';
import type { RunnerPool } from './useRunnerPool';

// Why a removal would leave sandboxes on the host, by the server's refusal.
const UNMOVED_REASONS: Record<string, (host: string) => string> = {
  no_move_target: (host) =>
    `No other server can take the sandboxes on ${host} now, or checkpoints are off.`,
  cannot_move: (host) =>
    `Some sandboxes on ${host} have no checkpoint another server can restore, for example ` +
    'because a checkpoint failed, so they cannot move. The others still move first.',
};

/** The toast that says where new sandboxes start. */
const START_HERE = 'start-new-sandboxes';

/** Whether Remove now offers to cut short what a removal still waits for. */
export function removalWaits(host: AgentRunnerHost): boolean {
  return Boolean(host.removal_pending) && (host.slots_used > 0 || (host.sandboxes_left ?? 0) > 0);
}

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
  const forEach = (hosts: AgentRunnerHost[], act: (host: string) => Promise<AgentRunnerHostPool>) =>
    run(async () => {
      let answer: AgentRunnerHostPool | null = null;
      try {
        for (const { host } of hosts) answer = await act(host);
      } catch (e) {
        // What was done before the refusal shows as well.
        if (answer) void load(true);
        throw e;
      }
      return answer ?? getAgentRunnerHosts();
    }, null);

  // A busy host is not cut off: it stops taking new work, and the control plane removes it once
  // its turns and environment runs end. Its sandboxes move to other servers first when they can.
  // When some would stay on it, the server says why, and removing anyway is the administrator's
  // decision.
  const removeOnceIdle = (host: string) =>
    run(
      async () => {
        try {
          return await removeAgentRunnerHost(host, false);
        } catch (e) {
          if (!(e instanceof APIError)) throw e;
          const why = UNMOVED_REASONS[e.code];
          if (why === undefined) throw e;
          const anyway = await confirm({
            title: 'Remove server',
            danger: true,
            confirmLabel: 'Remove anyway',
            children:
              `${why(host)} Removing it anyway leaves them on it, and their chats cannot ` +
              'continue until it returns. Remove anyway?',
          });
          return anyway ? removeAgentRunnerHost(host, false, true) : getAgentRunnerHosts();
        }
      },
      (next) => {
        const after = next.hosts.find((item) => item.host === host);
        if (!after?.removal_pending) {
          return after?.status === 'disabled' ? `Removed ${host}.` : null;
        }
        return after.removal_moves_out
          ? `${host} takes no new turns, moves its sandboxes to other servers, and is removed once they have moved.`
          : `${host} takes no new turns and is removed when its ${countOf(after.slots_used, 'turn or environment run finishes', 'turns or environment runs finish')}.`;
      },
    );

  // The way out of waiting, with the consequence stated before the request.
  const removeNow = async ({ host, slots_used, sandboxes_left }: AgentRunnerHost) => {
    const agreed = await confirm({
      title: 'Remove server now',
      danger: true,
      confirmLabel: 'Remove now',
      children:
        `${host} is still running ${countOf(slots_used, 'turn or environment run', 'turns or environment runs')} and holds ${countOf(sandboxes_left ?? 0, 'sandbox', 'sandboxes')} ` +
        'not yet moved. Removing it now ends the turns: their leases expire now, and the ' +
        'work is requeued once, or a chat whose turn may already have run is marked lost. ' +
        'Environment tests and prebuilds fail. Sandboxes not yet moved stay on it. Remove now?',
    });
    if (agreed) run(() => removeAgentRunnerHost(host, true), `Removed ${host}.`);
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
    remove: (host: AgentRunnerHost) =>
      removalWaits(host) ? void removeNow(host) : removeOnceIdle(host.host),
    forget: (host: string) => void forget(host),
    setSlots: (host: string, slots: number) =>
      run(() => setAgentRunnerHostSlots(host, slots), null),
    setSetting: (host: string, key: string, value: number | null) =>
      run(() => setAgentRunnerHostSettings(host, { [key]: value }), null),
  };
}

export type HostActions = ReturnType<typeof useHostActions>;
