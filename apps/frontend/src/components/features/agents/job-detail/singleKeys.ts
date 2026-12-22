'use client';

// Keys pressed alone on a conversation's page. They answer only while focus is
// outside every field, dialog and menu, and outside the workspace and its
// terminals, which keep their own keys.

import { useEffect } from 'react';

import {
  KEYBOARD_INPUT_SELECTOR,
  trajectoryKeyAction,
  type TrajectoryKeyAction,
} from '@/lib/keyboardShortcuts';
import { OTHER_DIALOG } from './narrowSheet';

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

/**
 * `1`, `2` and `3` show the conversation's Chat, Trajectory and Context, from
 * any of them, while the account has single keys on.
 */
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
