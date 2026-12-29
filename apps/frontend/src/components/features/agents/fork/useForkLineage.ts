'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { getAgentJob, readTrajectory, type AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/trajectory/spans';
import { isMissing } from '../readFailures';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import type { AgentJob } from '../types';
import {
  MAX_FORK_DEPTH,
  copiedRows,
  forkAnchorOf,
  inheritedSteps,
  withInheritedSteps,
  type ForkParent,
  type InheritedSteps,
} from './forkLineage';

export interface ForkLineage {
  parent: ForkParent;
  inherited: InheritedSteps;
  copiedJobIds: ReadonlySet<string>;
}

const IDLE: InheritedSteps = { status: 'idle', steps: [] };
const LOADING: InheritedSteps = { status: 'loading', steps: [] };

/** What the task that `jobId` is a turn of did in its own turns up to `through`. */
async function readAttempts(
  jobId: string,
  through: number,
  signal: AbortSignal,
): Promise<AttemptLog[]> {
  const attempts = (await readTrajectory(jobId, { signal })) ?? [];
  return attempts.filter((attempt) => attempt.turn_no <= through);
}

/**
 * Read the inherited turns' attempts up the chain of forks. Only the task the fork came from must
 * be readable: an earlier one that is not, or is past `MAX_FORK_DEPTH`, makes the result not
 * `complete`.
 */
async function readInherited(
  anchorJobId: string,
  through: number,
  signal: AbortSignal,
): Promise<{ attempts: AttemptLog[]; complete: boolean }> {
  let row = await getAgentJob(anchorJobId);
  let last = through;
  const attempts = await readAttempts(row.id, last, signal);
  let complete = true;
  for (let depth = 2; row.fork_anchor_job_id; depth += 1) {
    if (depth > MAX_FORK_DEPTH) {
      complete = false;
      break;
    }
    try {
      row = await getAgentJob(row.fork_anchor_job_id);
      // The turns a task copied from the one before end at its fork point.
      last = Math.min(last, row.turn_no);
      attempts.push(...(await readAttempts(row.id, last, signal)));
    } catch {
      signal.throwIfAborted();
      complete = false;
      break;
    }
  }
  signal.throwIfAborted();
  return { attempts, complete };
}

/** Where the shown fork came from, or null. The inherited steps are read once `load` is true. */
export function useForkLineage({
  job,
  threadJobs,
  load,
}: {
  job: Pick<AgentJob, 'forkSourceJobId'>;
  threadJobs: readonly AgentJobApi[];
  load: boolean;
}): ForkLineage | null {
  const copied = useMemo(() => copiedRows(threadJobs), [threadJobs]);
  const anchorJobId = forkAnchorOf(job, copied);
  const turnNo = copied.at(-1)?.turn_no ?? 0;
  const [read, setRead] = useState<{ anchorJobId: string; parent: Omit<ForkParent, 'turnNo'> }>();
  const [steps, setSteps] = useState<{ anchorJobId: string; inherited: InheritedSteps }>();

  useEffect(() => {
    if (!anchorJobId) return;
    let cancelled = false;
    getAgentJob(anchorJobId).then(
      (row) => {
        if (!cancelled)
          setRead({
            anchorJobId,
            parent: {
              anchorJobId,
              title: row.title ?? undefined,
              sandboxId: row.sandbox_id ?? undefined,
              state: 'ready',
            },
          });
      },
      (cause: unknown) => {
        if (cancelled) return;
        const state = isMissing(cause) ? 'missing' : 'failed';
        setRead({ anchorJobId, parent: { anchorJobId, state } });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [anchorJobId]);

  // Kept when the trajectory closes: a copied turn never changes. A failed read is forgotten, so
  // opening the trajectory or Retry (`attempt`) reads again.
  const started = useRef<{ anchorJobId: string; controller: AbortController } | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(
    () => () => {
      started.current?.controller.abort();
      started.current = null;
    },
    [],
  );
  useEffect(() => {
    if (!load || !anchorJobId || turnNo === 0 || started.current?.anchorJobId === anchorJobId)
      return;
    started.current?.controller.abort();
    const controller = new AbortController();
    started.current = { anchorJobId, controller };
    setSteps({ anchorJobId, inherited: LOADING });
    readInherited(anchorJobId, turnNo, controller.signal).then(
      ({ attempts, complete }) => {
        if (controller.signal.aborted) return;
        const inherited: InheritedSteps = {
          status: complete ? 'ready' : 'partial',
          steps: inheritedSteps(attempts, copied),
        };
        setSteps({ anchorJobId, inherited });
      },
      () => {
        if (controller.signal.aborted) return;
        started.current = null;
        const retry = () => setAttempt((count) => count + 1);
        setSteps({ anchorJobId, inherited: { status: 'failed', steps: [], retry } });
      },
    );
  }, [anchorJobId, attempt, copied, load, turnNo]);

  const copiedJobIds = useMemo(() => new Set(copied.map((row) => row.id)), [copied]);
  return useMemo(() => {
    if (!anchorJobId) return null;
    const parent: ForkParent =
      read?.anchorJobId === anchorJobId
        ? { ...read.parent, turnNo }
        : { anchorJobId, turnNo, state: 'loading' };
    const inherited = steps?.anchorJobId === anchorJobId ? steps.inherited : IDLE;
    return { parent, inherited, copiedJobIds };
  }, [anchorJobId, copiedJobIds, read, steps, turnNo]);
}

export function useForkedTrajectory(
  steps: TrajectoryStep[],
  lineage: ForkLineage | null,
  narrowed: boolean,
): { steps: TrajectoryStep[]; inherited?: InheritedSteps } {
  return useMemo(() => {
    if (!lineage || narrowed) return { steps };
    const { inherited, copiedJobIds } = lineage;
    return { steps: withInheritedSteps(steps, inherited.steps, copiedJobIds), inherited };
  }, [lineage, narrowed, steps]);
}

export function useInspectorSteps(
  steps: TrajectoryStep[],
  lineage: ForkLineage | null,
): TrajectoryStep[] {
  const inherited = lineage?.inherited.steps;
  return useMemo(() => (inherited?.length ? [...inherited, ...steps] : steps), [inherited, steps]);
}
