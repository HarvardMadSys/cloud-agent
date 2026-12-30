'use client';

import { useEffect, useState } from 'react';

import { ABOVE_WAIT_MS } from '@/components/ui/BelowRead';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, useArrived } from '@/lib/onDemand';

import type { NeedsOfPool } from './poolRules';
import type { ComputeGroupsProps } from './servers/ComputeGroups';

let needsOfPool: NeedsOfPool | undefined;
export const ComputeGroups = onDemand<ComputeGroupsProps>(
  async () => {
    const file = await import('./servers/ComputeGroups');
    needsOfPool = file.poolNeeds;
    return file.ComputeGroups;
  },
  (_, waiting) => <PartWaiting {...waiting} />,
);
/** What auto-scaling needs before it can be on, from the same file. */
export const useNeedsOfPool = () => (useArrived(ComputeGroups) ? needsOfPool : undefined);
/** The subjects that `ComputeGroups` draws. */
const COMPUTE = ['servers', 'auto-scaling'];
export const isCompute = (subject: string) => COMPUTE.includes(subject);

/** Whether `ComputeGroups` can be drawn: its code is there, or could not be had, which it says. */
function useComputeCode(): boolean {
  const [isOver, setOver] = useState(ComputeGroups.arrived);
  useEffect(() => {
    const over = () => setOver(true);
    void ComputeGroups.load().then(over, over);
  }, []);
  return isOver;
}

/**
 * Whether to draw the settings of `subject`, whose code is loaded here. Those of servers have rows
 * over them that are as high as what they say, so they wait until that is `answered` (or failed),
 * but for `ABOVE_WAIT_MS` at most. A subject that was drawn once does not wait again: what is read
 * for it then comes behind what is shown.
 */
export function useSubjectDrawn(subject: string | undefined, answered: boolean): boolean {
  const code = useComputeCode();
  const [drawn, setDrawn] = useState<readonly string[]>([]);
  const waiting = subject && isCompute(subject) && !drawn.includes(subject) ? subject : null;
  if (waiting && answered) setDrawn([...drawn, waiting]);
  useEffect(() => {
    if (!waiting) return undefined;
    const timer = setTimeout(() => setDrawn((all) => [...all, waiting]), ABOVE_WAIT_MS);
    return () => clearTimeout(timer);
  }, [waiting]);
  if (!subject) return false;
  return !isCompute(subject) || (code && (answered || !waiting));
}
