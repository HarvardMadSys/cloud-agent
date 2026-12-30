import { useEffect, useRef, useState } from 'react';

import {
  forgetAgentRunnerHost,
  removeAgentRunnerHost,
  setActiveAgentRunnerHost,
  type AgentRunnerHostPool,
} from '@/lib/api/admin';
import {
  removeComputeServer,
  type ComputeAllocation,
  type ComputeOperation,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';

import type { KnownHost } from '../../hosts/hostState';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import { accessDenied, countOf } from '../../shared';
import {
  changeOf,
  NOTHING_LEFT,
  planOf,
  refusalOf,
  samePlan,
  type Agreement,
  type Plan,
  type Refusal,
  type Stop,
} from './removal';

/** What a removal is about: a whole server, or with `records` null one of its nodes. */
export interface Removal {
  hosts: KnownHost[];
  /** What is on record for the server, which goes once nothing of it is left to stop. */
  records: { hosts: string[]; allocation: ComputeAllocation | null } | null;
  /** Its provider's name. */
  source: string;
  /** What was asked of the providers, newest first. */
  operations: ComputeOperation[];
  pool: RunnerPool;
  /** Reads the server again: on opening, and after a refusal, which may have changed it. */
  onRead: () => Promise<unknown>;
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

/** Holds the dialog until the server was read again: what the page shows may be from before. */
function useReadAgain(read: () => Promise<unknown>): boolean {
  const [reading, setReading] = useState(true);
  const first = useRef(read);
  useEffect(() => {
    let open = true;
    void first.current().finally(() => {
      if (open) setReading(false);
    });
    return () => {
      open = false;
    };
  }, []);
  return reading;
}

const UNRECORDED: string[] = [];

/**
 * The steps of a removal. A yes holds for what the dialog says: when the server changes while it
 * is open, every choice is dropped, and it asks again. A step that was done is not repeated after
 * a refusal.
 */
export function useRemoval({
  hosts,
  records,
  source,
  operations,
  pool,
  onRead,
  onStopped,
  onForgotten,
}: Removal) {
  const allocation = records?.allocation ?? null;
  const reading = useReadAgain(onRead);
  const [done, setDone] = useState<Stop[]>([]);
  const [kept] = useState(() => [...new Set(records?.hosts ?? UNRECORDED)]);
  const [recorded, setRecorded] = useState(kept);
  /** What a refusal told of the server that its state does not show. */
  const [told, setTold] = useState<Plan | null>(null);
  const plan = told ?? planOf(hosts, allocation, operations, { done, records: records !== null });
  const [asked, setAsked] = useState(plan);
  /** The dialog has shown the server as it was read on opening. */
  const [shown, setShown] = useState(false);
  const [gone, setGone] = useState(false);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const [agreed, setAgreed] = useState(false);
  const [changed, setChanged] = useState({ times: 0, words: '' });
  const { busy, run } = useAction();

  const left = asked.stops.filter((stop) => !done.some(({ host }) => host === stop.host));
  if (busy === false && !samePlan({ ...asked, stops: left }, plan)) {
    setAsked(plan);
    // Nothing was asked yet while it is read, unless the box was ticked already.
    if (shown || gone) {
      setGone(false);
      setAgreed(false);
      setRefusal(null);
      setChanged({ times: changed.times + 1, words: changeOf({ ...asked, stops: left }, plan) });
    }
  }

  if (!reading && !shown) setShown(true);

  async function stopAll(agreement?: Agreement): Promise<AgentRunnerHostPool | null> {
    let answer: AgentRunnerHostPool | null = null;
    // What was agreed to is about the host that was refused: the first one left.
    let once = agreement;
    for (const stop of left) {
      const { host, how } = stop;
      const why = gone ? 'gone' : how !== 'wait' && how;
      answer =
        once === 'leave'
          ? await removeAgentRunnerHost(host, false, true)
          : await removeAgentRunnerHost(host, once ?? why);
      once = undefined;
      pool.keep(answer);
      setDone((before) => [...before, stop]);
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

  async function act(agreement?: Agreement) {
    if (gone && allocation) {
      await unlessGone(removeComputeServer(allocation.id, allocation.revision, { force: true }));
      onForgotten();
      return;
    }
    const answer = await stopAll(agreement);
    if (answer && !gone) {
      const names = hosts.map((host) => host.host);
      onStopped(answer.hosts.some((host) => names.includes(host.host) && host.removal_pending));
      return;
    }
    await forgetAll();
    onForgotten();
  }

  function refuse(cause: unknown, stopping: boolean, agreement?: Agreement) {
    if (accessDenied(cause)) pool.deny();
    const code = cause instanceof APIError ? cause.code : '';
    const learn = (next: Plan) => {
      setTold(next);
      setAsked(next);
    };
    setAgreed(false);
    setChanged((before) => ({ ...before, words: '' }));
    setRefusal(refusalOf(cause, source, stopping, agreement));
    if (code === 'server_ended_records_kept') {
      // The server is recorded as gone now; only an ordinary removal is left.
      learn(NOTHING_LEFT);
      setGone(false);
    }
    // All that can still hold it is the release of what its acquisition set aside.
    if (allocation?.state === 'absent' && code === 'external_operation_unresolved')
      learn({ ...NOTHING_LEFT, gone: true });
    void onRead();
  }

  return {
    busy: busy !== false,
    reading,
    /** The hosts it stops, or none when only the records go. */
    first: [...done, ...left],
    /** Asked where nothing of the server answers. */
    gone: asked.gone ? { agreed: gone, agree: setGone } : null,
    release: asked.release,
    refusal: refusal && {
      ...refusal,
      words:
        progress({ done, left, hosts, gone, unrecorded: kept.length - recorded.length }) +
        refusal.words,
    },
    changed,
    agreed,
    setAgreed,
    blocked: !gone && refusal?.agree !== undefined && !agreed,
    remove: () => {
      const agreement = agreed ? refusal?.agree?.as : undefined;
      void run(async () => {
        try {
          await act(agreement);
        } catch (cause) {
          refuse(cause, left.length > 0, agreement);
          throw cause;
        }
      });
    },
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

/** What earlier tries have done, before what the last one was refused for. */
function progress({
  done,
  left,
  hosts,
  gone,
  unrecorded,
}: {
  done: Stop[];
  left: Stop[];
  hosts: KnownHost[];
  gone: boolean;
  unrecorded: number;
}): string {
  if (left.length > 0) {
    if (done.length === 0) return '';
    const leaving = hosts.filter(
      ({ host, removal_pending }) => removal_pending && done.some((stop) => stop.host === host),
    ).length;
    const all = done.length + left.length;
    const parts = [
      done.length > leaving && `${done.length - leaving} of ${all} hosts are removed. `,
      leaving > 0 && `${leaving} of ${all} hosts will be removed once their work has ended. `,
    ];
    return `${parts.filter(Boolean).join('')}${left[0].host}: `;
  }
  if (unrecorded > 0)
    return `${countOf(unrecorded, 'host record', 'host records')} removed. Remaining records: `;
  return done.length > 0 && gone ? 'The server is removed, and its record is kept. ' : '';
}
