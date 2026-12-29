'use client';

// Keys pressed alone answer only while focus is outside every field, dialog and menu, and outside
// the workspace.

import { useEffect } from 'react';

import {
  KEYBOARD_INPUT_SELECTOR,
  trajectoryKeyAction,
  type TrajectoryKeyAction,
} from '@/lib/keyboardShortcuts';
import { useSingleKeysPreference } from '@/lib/singleKeysPreference';
import { OTHER_DIALOG } from './narrowSheet';
import type { JobDetailPanels } from './useJobDetailPanels';

const OWNS_KEYS = `${KEYBOARD_INPUT_SELECTOR}, ${OTHER_DIALOG}, [role="menu"], [data-shortcut-recorder], #job-workspace-pane, .xterm`;

/** Whether a key pressed at `target` is the page's to answer. */
export function takesSingleKeys(target: EventTarget | null): boolean {
  return !(target instanceof Element && target.closest(OWNS_KEYS));
}

const VIEWS = {
  showChat: 'chat',
  showTrajectory: 'trajectory',
  showContext: 'context',
} as const satisfies Partial<Record<TrajectoryKeyAction, string>>;

/** `1`, `2` and `3` show Chat, Trajectory and Context while the account has single keys on. */
export function useViewKeys(
  show: (view: (typeof VIEWS)[keyof typeof VIEWS]) => void,
  enabled: boolean,
): void {
  useEffect(() => {
    if (!enabled) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      const action = trajectoryKeyAction(event);
      if (action === null || !Object.hasOwn(VIEWS, action)) return;
      if (event.repeat || !takesSingleKeys(event.target)) return;
      event.preventDefault();
      show(VIEWS[action as keyof typeof VIEWS]);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [show, enabled]);
}

/** Whether the task's page answers keys pressed alone; those of its views are answered here. */
export function useSingleKeys(
  { phone, workspaceOpen, setTab }: Pick<JobDetailPanels, 'phone' | 'workspaceOpen' | 'setTab'>,
  userId: string | undefined,
): boolean {
  const [chosen] = useSingleKeysPreference(userId);
  // A phone's bar keeps the focus over a part of the workspace, which covers the views.
  const answers = chosen && !(phone && workspaceOpen);
  useViewKeys(setTab, answers);
  return answers;
}
