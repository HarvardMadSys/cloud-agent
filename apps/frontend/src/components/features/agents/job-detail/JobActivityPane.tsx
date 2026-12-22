'use client';

// The pane docked beside the conversation that lists the shown turn's to-dos
// or its subagents, one list at a time: whether it shows, how it opens and
// closes, Escape inside it, and the pane itself.
//
// It shows only when the reader asks for it, from the header or the status
// line above the composer, and each task starts with it closed. From 1024px it
// sits beside the conversation; below that it is a sheet over the page.
// Leaving Chat closes it. It is one of the panes of the right-hand region: the
// workspace, the inspector and the subagent pane take it while they are open,
// and opening this pane closes them.

import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';
import { useT } from '@/components/providers';
import { KEYBOARD_INPUT_SELECTOR, isFreshEscape } from '@/lib/keyboardShortcuts';
import { PaneResizer } from '../PaneResizer';
import { ActivityWindow } from '../conversation/ActivityWindow';
import type { ActivityOverview } from '../conversation/activityOverview';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import { SheetScrim, sheetRole, useNarrowLayout, useSheet } from './narrowSheet';
import type { JobDetailPanels } from './useJobDetailPanels';
import type { OpenSubagent } from './useOpenSubagent';

/** The pane's element, which the header's toggles and the status line's to-dos control. */
export const ACTIVITY_PANE_ID = 'job-activity-window';

/** Which of the two lists the pane shows: they are never shown together. */
export type ActivityKind = 'todos' | 'subagents';

/**
 * Whether the pane has anything to show and shows it. Opening it closes the
 * workspace and the inspector, and the subagent pane gives way to it; closing
 * it returns focus to the toggle of the list it showed. Both lists belong to
 * Chat: no other view offers them. Subagents are listed here only where the
 * subagent pane beside Chat cannot show them, so they have one place at a time.
 */
export function useActivityPane({
  panels,
  overview,
}: {
  panels: JobDetailPanels;
  /** The shown turn's to-dos and subagents. */
  overview: ActivityOverview;
}) {
  const { activityOpen, setActivityOpen, activityToggleRef, tab, wideLayout } = panels;
  const { workspaceOpen, setWorkspaceOpen, inspector, setInspector, setFocusJobId } = panels;
  const [kind, setKind] = useState<ActivityKind>('todos');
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
  const onChat = tab === 'chat';
  const tasks = overview.taskActivity?.tasks ?? [];
  const hasTodos = onChat && tasks.length > 0;
  const hasSubagents = onChat && !wideLayout && overview.subagents.length > 0;
  const hasActivity = hasTodos || hasSubagents;
  // The to-dos' list opens before the turn has any, and says so.
  const has = kind === 'todos' ? onChat : hasSubagents;
  const activityVisible = activityOpen && has && !workspaceOpen && inspector === null;
  const closeActivity = useCallback(() => {
    setActivityOpen(false);
    const find = () =>
      document.querySelector<HTMLButtonElement>(`button[data-activity-toggle="${kind}"]`) ??
      activityToggleRef.current;
    const toggle = find();
    toggle?.focus();
    // A sheet leaves the page inert until the commit that closes it.
    if (toggle && document.activeElement !== toggle) {
      window.requestAnimationFrame(() => find()?.focus());
    }
  }, [activityToggleRef, kind, setActivityOpen]);
  const toggleActivity = useCallback(
    (of: ActivityKind = 'todos') => {
      if (activityVisible && of === kind) {
        closeActivity();
        return;
      }
      setWorkspaceOpen(false);
      setInspector(null);
      setFocusJobId(null);
      setKind(of);
      setActivityOpen(true);
    },
    [
      activityVisible,
      closeActivity,
      kind,
      setWorkspaceOpen,
      setActivityOpen,
      setFocusJobId,
      setInspector,
    ],
  );
  return {
    overview,
    hasActivity,
    hasTodos,
    /** Whether the to-dos' toggle shows: on Chat, with or without to-dos. */
    todosShown: onChat,
    hasSubagents,
    /** How many of the turn's to-dos are marked completed, and how many there are. */
    todosDone: tasks.filter((task) => task.status === 'completed').length,
    todosTotal: tasks.length,
    subagentCount: overview.subagents.length,
    activityVisible,
    /** The list the pane shows, while it shows. */
    shownKind: activityVisible ? kind : null,
    closeActivity,
    toggleActivity,
  };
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

/** The pane, while it shows: the shown turn's to-dos, or the subagents it started. */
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
  const { activityVisible, closeActivity, overview, shownKind } = activity;
  const kind = shownKind ?? 'todos';
  const name = t(`activityWindow.name.${kind}`);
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
          label={t('activityWindow.resize', { name })}
          controls={ACTIVITY_PANE_ID}
          className="hidden lg:block"
        />
      )}
      <aside
        ref={pane}
        id={ACTIVITY_PANE_ID}
        {...sheetRole(sheet)}
        aria-label={t('activityWindow.region', {
          title: t(kind === 'todos' ? 'activityWindow.tasks' : 'activityWindow.subagents'),
        })}
        data-kind={kind}
        tabIndex={sheet ? -1 : undefined}
        style={{ '--job-activity-width': `${activityPane.width}px` } as CSSProperties}
        className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-surface outline-none lg:ui-enter max-lg:ui-sheet-enter lg:w-[var(--job-activity-width)] max-lg:fixed max-lg:inset-y-0 max-lg:right-0 max-lg:z-40 max-lg:w-[min(25rem,calc(100vw-3rem))] max-lg:border-l max-lg:border-border max-lg:shadow-2xl max-sm:w-full"
      >
        <ActivityWindow
          kind={kind}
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
