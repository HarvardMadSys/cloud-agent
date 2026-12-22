'use client';

// The To-dos and subagents pane, docked beside the conversation: whether it
// shows, how it opens and closes, Escape inside it, and the pane itself.
//
// It shows only when the reader asks for it, from the header or the status
// line above the composer, and each task starts with it closed. From 1024px it
// sits beside the conversation; below that it is a sheet over the page.
// Leaving Chat closes it. It is one of the panes of the right-hand region: the
// workspace, the inspector and the subagent pane take it while they are open,
// and opening this pane closes them.

import { useCallback, useEffect, useRef, type CSSProperties } from 'react';
import { useT } from '@/components/providers';
import { KEYBOARD_INPUT_SELECTOR, isFreshEscape } from '@/lib/keyboardShortcuts';
import { PaneResizer } from '../PaneResizer';
import { ActivityWindow } from '../conversation/ActivityWindow';
import { hasActivityOverview, type ActivityOverview } from '../conversation/activityOverview';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import { SheetScrim, sheetRole, useNarrowLayout, useSheet } from './narrowSheet';
import type { JobDetailPanels } from './useJobDetailPanels';
import type { OpenSubagent } from './useOpenSubagent';

/** The pane's element, which the header's toggle and the status line's to-dos control. */
export const ACTIVITY_PANE_ID = 'job-activity-window';

/**
 * Whether the pane has anything to show and shows it. Opening it closes the
 * workspace and the inspector, and the subagent pane gives way to it; closing
 * it returns focus to the header's toggle.
 */
export function useActivityPane({
  panels,
  overview,
}: {
  panels: JobDetailPanels;
  /** The shown turn's to-dos and subagents. */
  overview: ActivityOverview;
}) {
  const { activityOpen, setActivityOpen, activityToggleRef, tab } = panels;
  const { workspaceOpen, setWorkspaceOpen, inspector, setInspector, setFocusJobId } = panels;
  // Leaving Chat closes the pane, so the other views have the page's width and
  // its region. A switch to Chat keeps it: opening a subagent from it is one.
  const shownTab = useRef(tab);
  useEffect(() => {
    if (shownTab.current === tab) return;
    shownTab.current = tab;
    if (tab === 'chat') return;
    // Focus inside the closing pane goes back to its toggle, not the page.
    if (document.activeElement?.closest(`#${ACTIVITY_PANE_ID}`)) {
      activityToggleRef.current?.focus();
    }
    setActivityOpen(false);
  }, [tab, setActivityOpen, activityToggleRef]);
  const hasActivity = hasActivityOverview(overview);
  const activityVisible = activityOpen && hasActivity && !workspaceOpen && inspector === null;
  const closeActivity = useCallback(() => {
    setActivityOpen(false);
    const toggle = activityToggleRef.current;
    toggle?.focus();
    // A sheet leaves the page inert until the commit that closes it.
    if (toggle && document.activeElement !== toggle) {
      window.requestAnimationFrame(() => toggle.focus());
    }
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
  return { overview, hasActivity, activityVisible, closeActivity, toggleActivity };
}

export type ActivityPaneState = ReturnType<typeof useActivityPane>;

/** Escape inside the pane closes it, unless a field or a dialog in it has the key. */
export function useActivityPaneEscape({ activityVisible, closeActivity }: ActivityPaneState) {
  useEffect(() => {
    if (!activityVisible) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (
        !isFreshEscape(event) ||
        !target?.closest(`#${ACTIVITY_PANE_ID}`) ||
        target.closest(`${KEYBOARD_INPUT_SELECTOR}, [role="dialog"]:not(#${ACTIVITY_PANE_ID})`)
      )
        return;
      event.preventDefault();
      event.stopPropagation();
      closeActivity();
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [activityVisible, closeActivity]);
}

/** The pane, while it shows: the shown turn's to-dos and the subagents it started. */
export function JobActivityPane({
  activity,
  panels,
  currentTurn,
  attemptNo,
  openSubagent,
}: {
  activity: ActivityPaneState;
  panels: JobDetailPanels;
  currentTurn: Pick<ConversationTurnDescription, 'jobId' | 'displayNo'>;
  attemptNo: number;
  openSubagent: OpenSubagent['openSubagent'];
}) {
  const t = useT();
  const { activityVisible, closeActivity, overview } = activity;
  const { subagent, setTab, setSubagent, activityPane } = panels;
  const pane = useRef<HTMLElement>(null);
  const narrow = useNarrowLayout();
  const sheet = narrow && activityVisible;
  useSheet(pane, sheet, closeActivity);
  if (!activityVisible) return null;
  return (
    <>
      {sheet ? (
        <SheetScrim onClose={closeActivity} />
      ) : (
        <PaneResizer
          pane={activityPane}
          label={t('activityWindow.resize')}
          controls={ACTIVITY_PANE_ID}
          className="hidden lg:block"
        />
      )}
      <aside
        ref={pane}
        id={ACTIVITY_PANE_ID}
        {...sheetRole(sheet)}
        aria-label={t('jobPage.activity')}
        tabIndex={sheet ? -1 : undefined}
        style={{ '--job-activity-width': `${activityPane.width}px` } as CSSProperties}
        className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-surface outline-none lg:w-[var(--job-activity-width)] max-lg:fixed max-lg:inset-y-0 max-lg:right-0 max-lg:z-40 max-lg:w-[min(25rem,calc(100vw-3rem))] max-lg:border-l max-lg:border-border max-lg:shadow-2xl max-sm:w-full"
      >
        <ActivityWindow
          overview={overview}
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
      </aside>
    </>
  );
}
