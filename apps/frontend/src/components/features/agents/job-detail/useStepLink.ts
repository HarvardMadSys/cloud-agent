'use client';

// The step in the inspector, in the page's address: `#run-2/step-tool:1:toolu_x`.
// Selecting a step writes its fragment, closing the inspector clears it, and an
// address that names a step opens the Trajectory tab and selects it once the
// page has read its run. The fragment survives the page moving to a newer run
// (`showTurn` keeps it), and a run number names the same run on every turn's
// address, so a link keeps working after more runs. Once the page has read
// every step, a fragment that names none of them is taken out, with a note.

import { useCallback, useEffect, useRef } from 'react';
import toast from 'react-hot-toast';

import { useT } from '@/components/providers';
import type { InspectorSelection } from '../trajectory/trajectoryInspectorTabs';
import { isStepAnchor, stepAnchor, stepFromAnchor } from '../trajectory/trajectoryNavigation';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';

/**
 * Put `fragment` in the address, or take a step's fragment out, in place:
 * selecting steps adds no history entries for Back to walk through.
 */
function showFragment(fragment: string): void {
  const { pathname, search, hash } = window.location;
  const next = fragment ? `#${fragment}` : '';
  if (hash === next) return;
  window.history.replaceState(null, '', `${pathname}${search}${next}`);
}

export function useStepLink({
  inspector,
  steps,
  complete,
  openTrajectory,
  selectStep,
}: {
  inspector: InspectorSelection | null;
  /** The built steps: empty until the Trajectory tab or the inspector needs them. */
  steps: TrajectoryStep[];
  /** `steps` are built from every event of the conversation: no more are on their way. */
  complete: boolean;
  openTrajectory: () => void;
  selectStep: (key: string) => void;
}): void {
  const t = useT();
  // A fragment the address named and the page has not selected yet: its run
  // may still be loading.
  const pending = useRef<string | null>(null);
  const missing = t('trajectory.linkMissing');
  const latest = useRef({ steps, complete, openTrajectory, selectStep, missing });
  latest.current = { steps, complete, openTrajectory, selectStep, missing };

  const resolve = useCallback(() => {
    const hash = pending.current;
    if (hash === null) return;
    const step = stepFromAnchor(latest.current.steps, hash);
    if (step) {
      pending.current = null;
      latest.current.selectStep(step.key);
    } else if (latest.current.complete) {
      // Every step is read and none is the one named: a stale or mistyped link.
      pending.current = null;
      showFragment('');
      toast(latest.current.missing);
    }
  }, []);

  // On arrival, and when the reader edits the fragment of an open page.
  useEffect(() => {
    const read = () => {
      const { hash } = window.location;
      if (!isStepAnchor(hash)) return;
      pending.current = hash;
      latest.current.openTrajectory();
      resolve();
    };
    read();
    window.addEventListener('hashchange', read);
    return () => window.removeEventListener('hashchange', read);
  }, [resolve]);

  useEffect(resolve, [steps, complete, resolve]);

  const selectedKey = inspector?.kind === 'step' ? inspector.stepKey : null;
  // A step the reader chose replaces the one the address named.
  useEffect(() => {
    if (selectedKey !== null) pending.current = null;
  }, [selectedKey]);
  useEffect(() => {
    // The step the address names, still being read, keeps its fragment.
    if (pending.current !== null) return;
    const step =
      selectedKey === null ? undefined : steps.find((candidate) => candidate.key === selectedKey);
    if (step) showFragment(stepAnchor(step));
    else if (selectedKey === null && isStepAnchor(window.location.hash)) showFragment('');
  }, [selectedKey, steps]);
}
