'use client';

// The Trajectory tab's single-key shortcuts (`TRAJECTORY_KEYS`). They answer
// only while focus is outside every field, dialog and menu, and outside the
// workspace and its terminals, which keep their own keys.

import { useEffect, useRef } from 'react';

import {
  KEYBOARD_INPUT_SELECTOR,
  trajectoryKeyAction,
  type TrajectoryKeyAction,
} from '@/lib/keyboardShortcuts';
import { OTHER_DIALOG } from '../job-detail/narrowSheet';
import { adjacentRun, adjacentStep, nextError } from './trajectoryNavigation';
import type { TrajectoryStep } from './trajectorySteps';

const OWNS_KEYS = `${KEYBOARD_INPUT_SELECTOR}, ${OTHER_DIALOG}, [role="menu"], [data-shortcut-recorder], #job-workspace-pane, .xterm`;

/** Actions that do something once per press, so a held key does not repeat them. */
const ONCE: ReadonlySet<TrajectoryKeyAction> = new Set(['copyStep', 'help']);

/** The step a movement key goes to, or undefined for the keys that do not move. */
function target(
  action: TrajectoryKeyAction,
  all: TrajectoryStep[],
  listed: TrajectoryStep[],
  selectedKey: string | null,
): TrajectoryStep | undefined {
  if (action === 'nextStep') return adjacentStep(all, listed, selectedKey, 1);
  if (action === 'previousStep') return adjacentStep(all, listed, selectedKey, -1);
  if (action === 'nextRun') return adjacentRun(all, listed, selectedKey, 1);
  if (action === 'previousRun') return adjacentRun(all, listed, selectedKey, -1);
  if (action === 'nextError') return nextError(all, listed, selectedKey);
  return undefined;
}

export function useTrajectoryKeys({
  all,
  listed,
  selectedKey,
  onSelectStep,
  onCopyStep,
  onHelp,
}: {
  /** Every step, in order, so a selection the filter hides still has neighbours. */
  all: TrajectoryStep[];
  /** The steps the list shows. */
  listed: TrajectoryStep[];
  selectedKey: string | null;
  onSelectStep: (key: string) => void;
  onCopyStep: (step: TrajectoryStep) => void;
  onHelp: () => void;
}): void {
  const latest = useRef({ all, listed, selectedKey, onSelectStep, onCopyStep, onHelp });
  latest.current = { all, listed, selectedKey, onSelectStep, onCopyStep, onHelp };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const action = trajectoryKeyAction(event);
      if (action === null || (event.repeat && ONCE.has(action))) return;
      if (event.target instanceof Element && event.target.closest(OWNS_KEYS)) return;
      const { all, listed, selectedKey, onSelectStep, onCopyStep, onHelp } = latest.current;
      // A key that has nothing to do here (no selection to copy, no step past
      // the last) is left to whatever else listens for it.
      if (action === 'help') {
        event.preventDefault();
        onHelp();
        return;
      }
      if (action === 'copyStep') {
        const step = all.find((candidate) => candidate.key === selectedKey);
        if (!step) return;
        event.preventDefault();
        onCopyStep(step);
        return;
      }
      const next = target(action, all, listed, selectedKey);
      if (!next) return;
      event.preventDefault();
      onSelectStep(next.key);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
}
