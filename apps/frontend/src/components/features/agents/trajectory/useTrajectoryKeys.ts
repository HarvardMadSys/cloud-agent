'use client';

// The Trajectory tab's single-key shortcuts (`TRAJECTORY_KEYS`). They answer
// only while focus is outside every field, dialog and menu, and outside the
// workspace and its terminals, which keep their own keys.

import { useEffect, useRef } from 'react';

import {
  isTrajectoryPrefix,
  trajectoryKeyAction,
  type TrajectoryKeyAction,
} from '@/lib/keyboardShortcuts';
import { takesSingleKeys } from '../job-detail/singleKeys';
import { adjacentRun, adjacentStep, nextError, type StepFilter } from './trajectoryNavigation';
import type { TrajectoryStep } from './trajectorySteps';

/** Actions that move the selection, which a held key repeats. The others act once per press. */
const REPEATS: ReadonlySet<TrajectoryKeyAction> = new Set([
  'nextStep',
  'previousStep',
  'nextRun',
  'previousRun',
  'nextError',
]);

/** How long after `f` the key that names a filter still counts as its second. */
const PREFIX_MS = 1500;

const FILTER_KEYS: Partial<Record<TrajectoryKeyAction, StepFilter>> = {
  filterErrors: 'errors',
  filterTools: 'tools',
  filterAssistant: 'model',
};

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

export interface TrajectoryKeyTargets {
  /** Every step, in order, so a selection the filter hides still has neighbours. */
  all: TrajectoryStep[];
  /** The steps the list shows. */
  listed: TrajectoryStep[];
  selectedKey: string | null;
  onSelectStep: (key: string) => void;
  onCopyStep: (step: TrajectoryStep) => void;
  onHelp: () => void;
  /** Focus the step search. */
  onSearch: () => void;
  /** Turn a filter chip on, or off when it is on. */
  onToggleFilter: (filter: StepFilter) => void;
  /** Open or fold the section at hand, and every section. False when the list has none. */
  onToggleSection: (focus: Element | null) => boolean;
  onToggleSections: () => boolean;
}

/** Do what `action` asks for. False when it has nothing to do here. */
function act(action: TrajectoryKeyAction, targets: TrajectoryKeyTargets, focus: Element | null) {
  const { all, listed, selectedKey } = targets;
  const filter = FILTER_KEYS[action];
  if (filter) {
    targets.onToggleFilter(filter);
    return true;
  }
  if (action === 'help') {
    targets.onHelp();
    return true;
  }
  if (action === 'search') {
    targets.onSearch();
    return true;
  }
  if (action === 'toggleSection') return targets.onToggleSection(focus);
  if (action === 'toggleSections') return targets.onToggleSections();
  if (action === 'copyStep') {
    const step = all.find((candidate) => candidate.key === selectedKey);
    if (step) targets.onCopyStep(step);
    return step !== undefined;
  }
  const next = target(action, all, listed, selectedKey);
  if (next) targets.onSelectStep(next.key);
  return next !== undefined;
}

/** The Trajectory's keys, while the account has single keys on. */
export function useTrajectoryKeys(targets: TrajectoryKeyTargets, enabled: boolean): void {
  const latest = useRef(targets);
  latest.current = targets;

  useEffect(() => {
    if (!enabled) return undefined;
    // When `f` was pressed, while the next key may name a filter.
    let prefixAt = Number.NEGATIVE_INFINITY;
    const onKeyDown = (event: KeyboardEvent) => {
      // Shift and the other modifiers come before the key they change.
      if (['Shift', 'Control', 'Alt', 'Meta'].includes(event.key)) return;
      const prefixed = event.timeStamp - prefixAt < PREFIX_MS;
      prefixAt = Number.NEGATIVE_INFINITY;
      if (!takesSingleKeys(event.target)) return;
      if (isTrajectoryPrefix(event)) {
        prefixAt = event.timeStamp;
        event.preventDefault();
        return;
      }
      const action = trajectoryKeyAction(event, prefixed);
      if (action === null || (event.repeat && !REPEATS.has(action))) return;
      // A key that has nothing to do here (no selection to copy, no step past
      // the last) is left to whatever else listens for it.
      const focus = event.target instanceof Element ? event.target : null;
      if (act(action, latest.current, focus)) event.preventDefault();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [enabled]);
}
