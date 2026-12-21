'use client';

// The Tasks and subagents window that floats over Chat: whether it shows, how
// it opens and closes, Escape inside it, and the window itself.

import { useCallback, useEffect, useRef } from 'react';
import { KEYBOARD_INPUT_SELECTOR, isFreshEscape } from '@/lib/keyboardShortcuts';
import { ActivityWindow } from '../conversation/ActivityWindow';
import { hasActivityOverview } from '../conversation/activityOverview';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import { FloatingActivityWindow } from '../conversation/FloatingActivityWindow';
import type { SubagentPaneState } from './JobSubagentPane';
import type { JobDetailPanels } from './useJobDetailPanels';
import type { OpenSubagent } from './useOpenSubagent';

/**
 * Whether the window has anything to show and shows it: it gives way to the
 * workspace and the inspector. Opening it closes them; closing it returns
 * focus to its toggle.
 */
export function useActivityWindow({
  panels,
  subagentPane,
}: {
  panels: JobDetailPanels;
  /** The window shows the pane's share of the turn's tasks and subagents. */
  subagentPane: Pick<SubagentPaneState, 'windowOverview'>;
}) {
  const { activityOpen, setActivityOpen, activityToggleRef, tab } = panels;
  // Leaving Chat closes the window, so it never lands over another tab's
  // controls. A switch to Chat keeps it: opening a subagent from it is one.
  const shownTab = useRef(tab);
  useEffect(() => {
    if (shownTab.current === tab) return;
    shownTab.current = tab;
    if (tab === 'chat') return;
    // Focus inside the closing window goes back to its toggle, not the page.
    if (document.activeElement?.closest('#job-activity-window')) {
      activityToggleRef.current?.focus();
    }
    setActivityOpen(false);
  }, [tab, setActivityOpen, activityToggleRef]);
  const { workspaceOpen, setWorkspaceOpen, inspector, setInspector, setFocusJobId } = panels;
  const hasActivity = hasActivityOverview(subagentPane.windowOverview);
  const activityVisible = activityOpen && hasActivity && !workspaceOpen && inspector === null;
  const closeActivity = useCallback(() => {
    setActivityOpen(false);
    activityToggleRef.current?.focus();
  }, [activityToggleRef, setActivityOpen]);
  const toggleActivity = useCallback(() => {
    if (activityVisible) {
      closeActivity();
      return;
    }
    setWorkspaceOpen(false);
    setInspector(null);
    setFocusJobId(null);
    setActivityOpen(true);
  }, [
    activityVisible,
    closeActivity,
    setWorkspaceOpen,
    setActivityOpen,
    setFocusJobId,
    setInspector,
  ]);
  return { hasActivity, activityVisible, closeActivity, toggleActivity };
}

export type ActivityWindowState = ReturnType<typeof useActivityWindow>;

/**
 * Escape inside the floating window closes it, unless a field or a dialog in
 * it has the key. A maximized window keeps Escape for restoring its size.
 */
export function useActivityWindowEscape(
  { activityVisible, closeActivity }: ActivityWindowState,
  { setWorkspaceOpen }: Pick<JobDetailPanels, 'setWorkspaceOpen'>,
) {
  useEffect(() => {
    if (!activityVisible) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (
        !isFreshEscape(event) ||
        !target?.closest('#job-activity-window') ||
        // A maximized panel restores on Escape; only the floating one closes.
        target.closest('#job-activity-window[data-maximized]') ||
        target.closest(`${KEYBOARD_INPUT_SELECTOR}, [role="dialog"]`)
      )
        return;
      event.preventDefault();
      event.stopPropagation();
      closeActivity();
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [activityVisible, closeActivity, setWorkspaceOpen]);
}

/** The window, above the composer: the shown turn's tasks and the subagents it started. */
export function JobActivityWindow({
  activity,
  panels,
  subagentPane,
  currentTurn,
  attemptNo,
  openSubagent,
  composerHeight,
}: {
  activity: ActivityWindowState;
  panels: JobDetailPanels;
  subagentPane: Pick<SubagentPaneState, 'windowOverview'>;
  currentTurn: Pick<ConversationTurnDescription, 'jobId' | 'displayNo'>;
  attemptNo: number;
  openSubagent: OpenSubagent['openSubagent'];
  composerHeight: number;
}) {
  const { activityVisible, closeActivity } = activity;
  const { subagent, setTab, setSubagent } = panels;
  return (
    <FloatingActivityWindow visible={activityVisible} bottom={composerHeight + 64}>
      {(moveHandleProps, maximize) => (
        <ActivityWindow
          moveHandleProps={moveHandleProps}
          maximize={maximize}
          overview={subagentPane.windowOverview}
          turnNo={currentTurn.displayNo}
          attemptNo={attemptNo}
          onClose={closeActivity}
          openSubagentKey={
            openSubagent && subagent?.jobId === currentTurn.jobId ? subagent.key : null
          }
          onOpenSubagent={(key) => {
            setTab('chat');
            setSubagent({ jobId: currentTurn.jobId, key });
          }}
        />
      )}
    </FloatingActivityWindow>
  );
}
