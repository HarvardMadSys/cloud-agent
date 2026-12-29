import { useState } from 'react';

import {
  forgetAgentRunnerHost,
  removeAgentRunnerHost,
  setActiveAgentRunnerHost,
  type AgentRunnerHost,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';
import { removeComputeServer, type ComputeAllocation } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';

import type { RunnerPool } from '../../hosts/useRunnerPool';
import { accessDenied, countOf } from '../../shared';
import { goneStatement, mayBeGone, refusalOf, stopsOf, type Refusal } from './removal';

/** What a removal is about: a whole server, or with `records` null one of its nodes. */
export interface Removal {
  hosts: AgentRunnerHost[];
  /** What is on record for the server, which goes once nothing of it is left to stop. */
  records: { hosts: string[]; allocation: ComputeAllocation | null } | null;
  /** Its provider's name. */
  source: string;
  pool: RunnerPool;
  /** Some of it is gone, or it changed meanwhile. */
  onChanged: () => void;
  /** Its hosts are stopped; `pending` once what they run has ended. */
  onStopped: (pending: boolean) => void;
  /** The server is off the list. */
  onForgotten: () => void;
}

/** The record is gone already, as when the answer to the last try was lost. */
async function unlessGone(request: Promise<unknown>): Promise<void> {
  try {
    await request;
  } catch (cause) {
    if (!(cause instanceof APIError && cause.statusCode === 404)) throw cause;
  }
}

/**
 * The steps of a removal, as they stood when its dialog opened: what happens to the server
 * meanwhile never turns a yes to one step into a yes to another. A step that was done is not
 * repeated after a refusal.
 */
export function useRemoval({
  hosts,
  records,
  source,
  pool,
  onChanged,
  onStopped,
  onForgotten,
}: Removal) {
  const allocation = records?.allocation ?? null;
  const [first] = useState(() => stopsOf(hosts));
  const [left, setLeft] = useState(first);
  const [kept] = useState(() => [...new Set(records?.hosts)]);
  const [recorded, setRecorded] = useState(kept);
  const [askGone, setAskGone] = useState(() => records !== null && mayBeGone(first, allocation));
  const [gone, setGone] = useState(false);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const [agreed, setAgreed] = useState(false);
  const { busy, run } = useAction();

  async function stopAll(): Promise<AgentRunnerHostPool | null> {
    let answer: AgentRunnerHostPool | null = null;
    // What was agreed to is about the host that was refused: the first one left.
    let agreement = agreed ? refusal?.agree?.as : undefined;
    for (const { host, now } of left) {
      answer =
        agreement === 'leave'
          ? await removeAgentRunnerHost(host, false, true)
          : await removeAgentRunnerHost(host, gone || now || agreement === 'now');
      agreement = undefined;
      pool.keep(answer);
      setLeft((current) => current.filter((item) => item.host !== host));
    }
    return answer;
  }

  async function forgetAll() {
    if (allocation) {
      await unlessGone(removeComputeServer(allocation.id, allocation.revision));
      return;
    }
    for (const host of recorded) {
      await unlessGone(forgetAgentRunnerHost(host));
      setRecorded((current) => current.filter((item) => item !== host));
    }
  }

  async function act() {
    if (gone && allocation) {
      await unlessGone(removeComputeServer(allocation.id, allocation.revision, { force: true }));
      onForgotten();
      return;
    }
    const answer = await stopAll();
    if (answer && !gone) {
      const names = hosts.map((host) => host.host);
      onStopped(answer.hosts.some((host) => names.includes(host.host) && host.removal_pending));
      return;
    }
    await forgetAll();
    onForgotten();
  }

  function refuse(cause: unknown, stopping: boolean) {
    if (accessDenied(cause)) pool.deny();
    const code = cause instanceof APIError ? cause.code : '';
    setAgreed(false);
    setRefusal(refusalOf(cause, source, stopping));
    if (code === 'server_ended_records_kept') {
      // The server is recorded as gone now; only an ordinary removal is left.
      setLeft([]);
      setAskGone(false);
      setGone(false);
    }
    // All that can still hold it is the release of what its acquisition set aside.
    if (allocation?.state === 'absent' && code === 'external_operation_unresolved')
      setAskGone(true);
    onChanged();
  }

  const done = first.length - left.length;
  const unrecorded = kept.length - recorded.length;
  let before = '';
  if (left.length > 0 && done > 0)
    before = `${done} of ${first.length} hosts are removed. ${left[0].host}: `;
  else if (left.length === 0 && unrecorded > 0)
    before = `${countOf(unrecorded, 'host record', 'host records')} removed. Remaining records: `;
  else if (left.length === 0 && done > 0 && gone)
    before = 'The server is removed, and its record is kept. ';

  return {
    busy: busy !== false,
    /** The hosts it stops, or none when only the records go. */
    first,
    /** Asked where nothing of the server answers. */
    gone: askGone ? { ...goneStatement(allocation, source), agreed: gone, agree: setGone } : null,
    refusal: refusal && { ...refusal, words: before + refusal.words },
    agreed,
    setAgreed,
    blocked: !gone && refusal?.agree !== undefined && !agreed,
    remove: () =>
      void run(async () => {
        try {
          await act();
        } catch (cause) {
          refuse(cause, left.length > 0);
          throw cause;
        }
      }),
    startElsewhere: () =>
      void run(async () => {
        try {
          pool.keep(await setActiveAgentRunnerHost(null));
          setRefusal(null);
        } catch (cause) {
          refuse(cause, false);
          throw cause;
        }
      }),
  };
}
