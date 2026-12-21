'use client';

// The step in the inspector, in the page's address: `#run-2/step-tool:1:toolu_x`.
// Selecting a step writes its fragment, closing the inspector clears it, and an
// address that names a step opens the Trajectory tab and selects it once the
// page has read its run. The fragment survives the page moving to a newer run
// (`showTurn` keeps it), and a run number names the same run on every turn's
// address, so a link keeps working after more runs.

import { useCallback, useEffect, useRef } from 'react';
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
  openTrajectory,
  selectStep,
}: {
  inspector: InspectorSelection | null;
  /** The built steps: empty until the Trajectory tab or the inspector needs them. */
  steps: TrajectoryStep[];
  openTrajectory: () => void;
  selectStep: (key: string) => void;
}): void {
  // A fragment the address named and the page has not selected yet: its run
  // may still be loading.
  const pending = useRef<string | null>(null);
  const latest = useRef({ steps, openTrajectory, selectStep });
  latest.current = { steps, openTrajectory, selectStep };

  const resolve = useCallback(() => {
    const hash = pending.current;
    if (hash === null) return;
    const step = stepFromAnchor(latest.current.steps, hash);
    if (!step) return;
    pending.current = null;
    latest.current.selectStep(step.key);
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

  useEffect(resolve, [steps, resolve]);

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
