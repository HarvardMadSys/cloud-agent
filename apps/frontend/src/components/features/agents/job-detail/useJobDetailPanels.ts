'use client';

import type { AgentJobApi, AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { RecordedFileSelection } from '../conversation/recordedTurnOutputs';
import {
  normalizeStepTab,
  type InspectorSelection,
  type RunTab,
  type StepTab,
} from '../trajectory/trajectoryInspectorTabs';
import { buildTrajectorySteps, type TrajectoryStep } from '../trajectory/trajectorySteps';
import { turnContextFromJobs } from '../trajectory/conversationSteps';
import type { AgentEvent, AgentJob } from '../types';
import { useResizablePane } from '../useResizablePane';
import { useStepLink } from './useStepLink';
import type { StepFilter } from '../trajectory/trajectoryNavigation';
import {
  useWorkspaceTabs,
  type SideChatTab,
  type WorkspaceTab,
} from '../workspace/useWorkspaceTabs';
import { opensContext } from '../context/contextPresent';
import { isEmptyMessageBoxEscape } from './escapeStopsRun';
import { OTHER_DIALOG } from './narrowSheet';
import { useKeyboardShortcuts } from '@/components/features/settings/keyboardShortcutPreferences';
import { KEYBOARD_INPUT_SELECTOR, isFreshEscape, matchesShortcut } from '@/lib/keyboardShortcuts';

export const WORKSPACE_WIDTH_STORAGE_KEY = 'agents.workspace.width';
const WORKSPACE_DEFAULT_WIDTH = 560;
const WORKSPACE_MIN_WIDTH = 360;
const WORKSPACE_MAX_WIDTH = 1200;
// The transcript is the reason the page exists; the workspace stops widening
// before the conversation and its composer get squeezed into a column.
const TRANSCRIPT_MIN_WIDTH = 400;
// The inspector is narrower than the workspace: it holds one step's detail,
// not a terminal. It still has to leave the trajectory list enough room to scan.
const INSPECTOR_WIDTH_STORAGE_KEY = 'agents.inspector.width';
const INSPECTOR_DEFAULT_WIDTH = 400;
const INSPECTOR_MIN_WIDTH = 320;
const INSPECTOR_MAX_WIDTH = 640;
const TRAJECTORY_MIN_WIDTH = 420;
// The subagent pane holds a column of boxes, or a grid of them once widened.
const SUBAGENT_PANE_WIDTH_STORAGE_KEY = 'agents.subagents.width';
const SUBAGENT_PANE_DEFAULT_WIDTH = 420;
const SUBAGENT_PANE_MIN_WIDTH = 320;
const SUBAGENT_PANE_MAX_WIDTH = 1200;
// The To-dos and subagents pane holds a list and summary cards.
const ACTIVITY_PANE_WIDTH_STORAGE_KEY = 'agents.activity.width';
const ACTIVITY_PANE_DEFAULT_WIDTH = 360;
const ACTIVITY_PANE_MIN_WIDTH = 300;
const ACTIVITY_PANE_MAX_WIDTH = 640;

/** The conversation's main views: its chat, its trajectory of steps, and its context. */
type ConversationView = 'chat' | 'trajectory' | 'context';

/** A delegated agent, named by the turn that started it and its overview key. */
export interface SubagentTarget {
  jobId: string;
  key: string;
}

const EMPTY_TRAJECTORY_STEPS: ReturnType<typeof buildTrajectorySteps> = [];

/**
 * Whether the open workspace fills the window. Full screen belongs to one
 * conversation's open workspace: closing it, or moving to another
 * conversation, gives the page back.
 */
function useWorkspaceFullScreen(workspaceOpen: boolean, workspaceScope: string) {
  const [fullScreenScope, setFullScreenScope] = useState<string | null>(null);
  useEffect(() => {
    if (!workspaceOpen) setFullScreenScope(null);
  }, [workspaceOpen]);
  // One identity for the memoized workspace panels, reading the current scope.
  const scope = useRef(workspaceScope);
  scope.current = workspaceScope;
  const toggle = useCallback(
    () => setFullScreenScope((current) => (current === scope.current ? null : scope.current)),
    [],
  );
  return [workspaceOpen && fullScreenScope === workspaceScope, toggle] as const;
}

/** Owns the mutually exclusive workspace and inspector, their focus, and retained panels. */
export function useJobDetailPanels({
  job,
  userId,
  events,
  threadJobs,
  eventsLoading = false,
}: {
  job: AgentJob;
  userId?: string;
  events: (AgentJobEventApi | AgentThreadEventApi)[];
  threadJobs: AgentJobApi[];
  /** The page is still reading the conversation's events. */
  eventsLoading?: boolean;
}) {
  const [shortcuts] = useKeyboardShortcuts(userId);
  const workspaceScope = JSON.stringify([userId, job.threadId]);
  const [tab, setTab] = useState<ConversationView>('chat');
  // Context insights link a conversation straight to its Context view.
  useEffect(() => {
    if (opensContext(window.location.search)) setTab('context');
  }, []);
  // The subagent being read, if any. Chat shows its own conversation and the
  // trajectory its steps; without one, both show the whole conversation.
  const [subagent, setSubagent] = useState<SubagentTarget | null>(null);
  const [openWorkspaceScope, setOpenWorkspaceScope] = useState<string | null>(null);
  const workspaceOpen = openWorkspaceScope === workspaceScope;
  const setWorkspaceOpen = useCallback(
    (open: boolean) => setOpenWorkspaceScope(open ? workspaceScope : null),
    [workspaceScope],
  );
  const [initializedWorkspace, setInitializedWorkspace] = useState<{
    scope: string;
    tabs: ReadonlySet<WorkspaceTab>;
  } | null>(null);
  useEffect(() => {
    setOpenWorkspaceScope(null);
    setInitializedWorkspace(null);
  }, [workspaceScope]);
  const [workspaceFullScreen, toggleWorkspaceFullScreen] = useWorkspaceFullScreen(
    workspaceOpen,
    workspaceScope,
  );
  // The subagent pane shows a turn's subagents unless the reader closed it in
  // this conversation; another conversation starts with it open again.
  const [subagentsClosedScope, setSubagentsClosedScope] = useState<string | null>(null);
  const subagentsOpen = subagentsClosedScope !== workspaceScope;
  const setSubagentsOpen = useCallback(
    (open: boolean) => setSubagentsClosedScope(open ? null : workspaceScope),
    [workspaceScope],
  );
  const workspaceTriggerRef = useRef<HTMLElement | null>(null);
  const focusWorkspaceRef = useRef(false);
  const [wideLayout, setWideLayout] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const query = window.matchMedia('(min-width: 1024px)');
    const sync = () => setWideLayout(query.matches);
    sync();
    query.addEventListener('change', sync);
    return () => query.removeEventListener('change', sync);
  }, []);
  // The To-dos and subagents pane opens only when the reader asks, and every
  // task starts with it closed: opened on its own it covered the agent's output.
  const [activityOpen, setActivityOpen] = useState(false);
  const activityToggleRef = useRef<HTMLButtonElement>(null);
  const workspaceTabs = useWorkspaceTabs(userId, job, threadJobs);
  const workspaceTab = workspaceTabs.selected;
  // Mount a panel only when first used, then retain it while hidden so closing
  // the workspace preserves terminals, file previews, and side chat drafts.
  const workspaceInitialized = workspaceOpen || initializedWorkspace?.scope === workspaceScope;
  // Git included: a large diff is the heaviest thing the workspace draws, and a
  // workspace opened on another tab has no reason to draw it.
  const gitInitialized =
    (workspaceOpen && workspaceTab === 'git') ||
    (initializedWorkspace?.scope === workspaceScope && initializedWorkspace.tabs.has('git'));
  const terminalInitialized =
    (workspaceOpen && workspaceTab === 'terminal') ||
    (initializedWorkspace?.scope === workspaceScope && initializedWorkspace.tabs.has('terminal'));
  const filesInitialized =
    (workspaceOpen && workspaceTab === 'files') ||
    (initializedWorkspace?.scope === workspaceScope && initializedWorkspace.tabs.has('files'));
  useEffect(() => {
    if (!workspaceOpen) return;
    setInitializedWorkspace((current) => {
      if (current?.scope === workspaceScope && current.tabs.has(workspaceTab)) return current;
      const tabs = new Set(current?.scope === workspaceScope ? current.tabs : []);
      tabs.add(workspaceTab);
      return { scope: workspaceScope, tabs };
    });
  }, [workspaceOpen, workspaceScope, workspaceTab]);
  // The workspace and the step inspector take turns in the same right region.
  const [inspector, setInspector] = useState<InspectorSelection | null>(null);
  const focusInspectorRef = useRef(false);
  const [trajectoryQuery, setTrajectoryQuery] = useState('');
  const [stepFilter, setStepFilter] = useState<StepFilter | null>(null);
  const [focusJobId, setFocusJobId] = useState<string | null>(null);
  const inspectorTriggerRef = useRef<HTMLElement | null>(null);
  const trajectoryContext = useMemo(() => {
    const context = turnContextFromJobs(threadJobs);
    if (
      !context.inputs?.some((input) => input.jobId === job.id) &&
      typeof job.prompt === 'string'
    ) {
      context.inputs = [
        ...(context.inputs ?? []),
        {
          jobId: job.id,
          turnNo: job.turnNo,
          text: job.prompt,
          at: job.createdAt ?? null,
        },
      ];
    }
    return context;
  }, [threadJobs, job.id, job.prompt, job.turnNo, job.createdAt]);
  // The diagnostic projection can be large. Keep a getter for transcript
  // clicks, and construct it only while a reader uses the trajectory/details.
  // Read with the same context, a streamed event builds only the turns it changed.
  const getTrajectorySteps = useMemo(() => {
    let steps: ReturnType<typeof buildTrajectorySteps> | undefined;
    return () => {
      steps ??= buildTrajectorySteps(events, trajectoryContext);
      return steps;
    };
  }, [events, trajectoryContext]);
  const trajectoryBuilt = tab === 'trajectory' || inspector !== null;
  const trajectorySteps = trajectoryBuilt ? getTrajectorySteps() : EMPTY_TRAJECTORY_STEPS;
  const [requestedFile, setRequestedFile] = useState<{
    scope: string;
    path: string;
    token: number;
  } | null>(null);
  const [recordedSelection, setRecordedFile] = useState<{
    scope: string;
    selection: RecordedFileSelection;
  } | null>(null);
  const recordedFile =
    recordedSelection?.scope === workspaceScope ? recordedSelection.selection : null;
  const workspacePane = useResizablePane({
    storageKey: WORKSPACE_WIDTH_STORAGE_KEY,
    defaultWidth: WORKSPACE_DEFAULT_WIDTH,
    minWidth: WORKSPACE_MIN_WIDTH,
    maxWidth: WORKSPACE_MAX_WIDTH,
    side: 'end',
    maxViewportFraction: 0.75,
    siblingMinWidth: TRANSCRIPT_MIN_WIDTH,
  });
  const inspectorPane = useResizablePane({
    storageKey: INSPECTOR_WIDTH_STORAGE_KEY,
    defaultWidth: INSPECTOR_DEFAULT_WIDTH,
    minWidth: INSPECTOR_MIN_WIDTH,
    maxWidth: INSPECTOR_MAX_WIDTH,
    side: 'end',
    maxViewportFraction: 0.6,
    siblingMinWidth: TRAJECTORY_MIN_WIDTH,
  });
  const subagentPane = useResizablePane({
    storageKey: SUBAGENT_PANE_WIDTH_STORAGE_KEY,
    defaultWidth: SUBAGENT_PANE_DEFAULT_WIDTH,
    minWidth: SUBAGENT_PANE_MIN_WIDTH,
    maxWidth: SUBAGENT_PANE_MAX_WIDTH,
    side: 'end',
    maxViewportFraction: 0.6,
    siblingMinWidth: TRANSCRIPT_MIN_WIDTH,
  });
  const activityPane = useResizablePane({
    storageKey: ACTIVITY_PANE_WIDTH_STORAGE_KEY,
    defaultWidth: ACTIVITY_PANE_DEFAULT_WIDTH,
    minWidth: ACTIVITY_PANE_MIN_WIDTH,
    maxWidth: ACTIVITY_PANE_MAX_WIDTH,
    side: 'end',
    maxViewportFraction: 0.5,
    siblingMinWidth: TRANSCRIPT_MIN_WIDTH,
  });
  // Measure every pane against the space remaining after the task sidebar.
  const { containerRef: workspaceContainerRef } = workspacePane;
  const { containerRef: inspectorContainerRef } = inspectorPane;
  const { containerRef: subagentContainerRef } = subagentPane;
  const { containerRef: activityContainerRef } = activityPane;
  const layoutContainerRef = useCallback(
    (node: HTMLElement | null) => {
      workspaceContainerRef(node);
      inspectorContainerRef(node);
      subagentContainerRef(node);
      activityContainerRef(node);
    },
    [activityContainerRef, inspectorContainerRef, subagentContainerRef, workspaceContainerRef],
  );

  // Every Markdown link in the transcript and every retained workspace panel
  // holds these actions. They keep one identity and read the latest state
  // through this ref, so a keystroke or a streamed event does not draw all of
  // those again just to hand them the same action.
  const latest = useRef({ workspaceOpen, workspaceScope, workspaceTabs, setWorkspaceOpen });
  latest.current = { workspaceOpen, workspaceScope, workspaceTabs, setWorkspaceOpen };

  const openWorkspace = useCallback((tab: WorkspaceTab) => {
    const { workspaceOpen, workspaceTabs, setWorkspaceOpen } = latest.current;
    if (!workspaceOpen) {
      const active = document.activeElement;
      workspaceTriggerRef.current = active instanceof HTMLElement ? active : null;
    }
    focusWorkspaceRef.current = true;
    setRecordedFile(null);
    workspaceTabs.select(tab);
    setWorkspaceOpen(true);
    setInspector(null);
  }, []);

  const openWorkspaceFile = useCallback(
    (path: string) => {
      const scope = latest.current.workspaceScope;
      setRequestedFile((current) => ({ scope, path, token: (current?.token ?? 0) + 1 }));
      openWorkspace('files');
    },
    [openWorkspace],
  );

  // A sign-in the page asked for: the Terminal tab of the workspace it names
  // starts the agent's own login once, then says the request is done. Done, it
  // is gone, so a Terminal tab mounted again later does not start another.
  const signInRequests = useRef(0);
  const [signInRequest, setSignInRequest] = useState<{ scope: string; token: number } | null>(null);
  const requestSignIn = useCallback(() => {
    signInRequests.current += 1;
    setSignInRequest({ scope: latest.current.workspaceScope, token: signInRequests.current });
    openWorkspace('terminal');
  }, [openWorkspace]);
  const signInRequestHandled = useCallback((token: number) => {
    setSignInRequest((current) => (current?.token === token ? null : current));
  }, []);

  const openRecordedFile = useCallback(
    (selection: RecordedFileSelection) => {
      openWorkspace('git');
      setRecordedFile({ scope: latest.current.workspaceScope, selection });
    },
    [openWorkspace],
  );

  // The side chat tab actions, with one identity for the memoized workspace panels.
  const addSideChat = useCallback(() => latest.current.workspaceTabs.add(), []);
  const closeSideChat = useCallback(
    (id: SideChatTab['id']) => latest.current.workspaceTabs.close(id),
    [],
  );

  const toggleWorkspace = useCallback(() => {
    if (workspaceOpen) {
      setWorkspaceOpen(false);
      const trigger = workspaceTriggerRef.current;
      workspaceTriggerRef.current = null;
      window.requestAnimationFrame(() => {
        if (trigger && document.contains(trigger) && !trigger.closest('[hidden]')) trigger.focus();
        else
          document
            .querySelector<HTMLButtonElement>('button[aria-controls="job-workspace-pane"]')
            ?.focus();
      });
    } else {
      const active = document.activeElement;
      workspaceTriggerRef.current = active instanceof HTMLElement ? active : null;
      focusWorkspaceRef.current = true;
      setInspector(null);
      setWorkspaceOpen(true);
    }
  }, [workspaceOpen, setWorkspaceOpen]);

  useEffect(() => {
    if (!workspaceOpen || !focusWorkspaceRef.current) return;
    focusWorkspaceRef.current = false;
    document.getElementById(`workspace-tab-${workspaceTab}`)?.focus();
  }, [workspaceOpen, workspaceTab, requestedFile?.token, recordedFile]);

  const closeInspector = useCallback(() => {
    setInspector(null);
    setFocusJobId(null);
    const trigger = inspectorTriggerRef.current;
    inspectorTriggerRef.current = null;
    // On a narrow screen the page behind the inspector's sheet is inert until
    // the next commit.
    window.requestAnimationFrame(() => {
      if (trigger && document.contains(trigger)) trigger.focus();
      else if (trigger) activityToggleRef.current?.focus();
    });
  }, []);

  // Remember what opened the panel so closing it can hand focus back.
  const rememberInspectorTrigger = useCallback(() => {
    const active = document.activeElement;
    if (!(active instanceof HTMLElement && active.closest('#job-inspector-pane'))) {
      inspectorTriggerRef.current = active instanceof HTMLElement ? active : null;
    }
    focusInspectorRef.current = true;
  }, []);

  useEffect(() => {
    if (!inspector || !focusInspectorRef.current) return;
    focusInspectorRef.current = false;
    // By its marker, not its label, which is in the reader's language.
    document
      .querySelector<HTMLButtonElement>('#job-inspector-pane [data-inspector-close]')
      ?.focus();
  }, [inspector]);

  const selectStep = useCallback(
    (stepKey: string) => {
      const step = getTrajectorySteps().find((candidate) => candidate.key === stepKey);
      rememberInspectorTrigger();
      setWorkspaceOpen(false);
      setInspector((current) => {
        const keepTab = current?.kind === 'step' && current.stepKey === stepKey;
        const tab: StepTab = keepTab ? current.tab : 'summary';
        return { kind: 'step', stepKey, tab: step ? normalizeStepTab(step, tab) : 'summary' };
      });
    },
    [rememberInspectorTrigger, setWorkspaceOpen, getTrajectorySteps],
  );

  // Every transcript row that can be inspected holds this action. It keeps one
  // identity and reads the latest steps and turns when it is used, so a
  // streamed event does not draw every row again to hand it the same action.
  const inspection = useRef({ getTrajectorySteps, selectStep, threadJobs });
  inspection.current = { getTrajectorySteps, selectStep, threadJobs };
  const inspectTranscriptEvent = useCallback((event: AgentEvent, eventJobId: string) => {
    const { getTrajectorySteps, selectStep, threadJobs } = inspection.current;
    const holds = (candidate: TrajectoryStep) =>
      candidate.jobId === eventJobId &&
      (candidate.sourceEvents.some((source) => source.id === event.sourceEventId) ||
        (event.kind === 'tool_use' &&
          event.id &&
          candidate.callId === event.id &&
          candidate.attemptId ===
            threadJobs.find((turn) => turn.id === eventJobId)?.current_attempt_id));
    const steps = getTrajectorySteps();
    // A call's record is also one of the records of the message that made it,
    // whose step comes first. A chip names the call, so its own step opens;
    // the step's Hierarchy link leads up to the message.
    const step =
      (event.kind === 'tool_use'
        ? steps.find((candidate) => candidate.kind === 'tool' && holds(candidate))
        : undefined) ?? steps.find(holds);
    if (step) selectStep(step.key);
  }, []);

  const openRun = useCallback(
    (jobId: string, turnNo: number) => {
      rememberInspectorTrigger();
      setWorkspaceOpen(false);
      setInspector({ kind: 'run', jobId, turnNo, tab: 'overview' });
      setTab('trajectory');
      setFocusJobId(jobId);
    },
    [rememberInspectorTrigger, setWorkspaceOpen],
  );

  // The Context view names a request by its stored event. Its step opens when
  // this page has read that event; otherwise the turn it belongs to does.
  const openContextPoint = useCallback(
    ({ jobId, turnNo, eventId }: { jobId: string; turnNo: number; eventId: number | null }) => {
      const holds = (candidate: TrajectoryStep) =>
        candidate.jobId === jobId && candidate.sourceEvents.some((event) => event.id === eventId);
      const step = eventId === null ? undefined : getTrajectorySteps().find(holds);
      if (!step) {
        openRun(jobId, turnNo);
        return;
      }
      setTab('trajectory');
      selectStep(step.key);
    },
    [getTrajectorySteps, openRun, selectStep],
  );

  // An address that names a step opens it, and the open step is in the address.
  useStepLink({
    inspector,
    steps: trajectorySteps,
    complete: trajectoryBuilt && !eventsLoading,
    openTrajectory: () => setTab('trajectory'),
    selectStep,
  });

  // `/context` opens the main Context view, beside Chat and Trajectory. The
  // workspace panel is left as it is: Context is not one of its tabs.
  const openContextView = useCallback(() => setTab('context'), []);

  // The trajectory's subagent filter, as its menu value: `[jobId, key]` or empty.
  const setSubagentFilter = useCallback((value: string) => {
    if (!value) {
      setSubagent(null);
      return;
    }
    const [jobId, key] = JSON.parse(value) as [string, string];
    setSubagent({ jobId, key });
  }, []);

  const selectInspectorTab = useCallback((next: StepTab | RunTab) => {
    setInspector((current) => {
      if (!current) return current;
      return current.kind === 'step'
        ? { ...current, tab: next as StepTab }
        : { ...current, tab: next as RunTab };
    });
  }, []);

  // Returning to Chat closes details selected from the trajectory.
  useEffect(() => {
    if (tab !== 'chat') return;
    setInspector(null);
    setFocusJobId(null);
  }, [tab]);

  // Escape closes this layer only. Controls that consume Escape themselves —
  // the composer while it holds text, the terminal, any dialog — keep it. So
  // does an element marked `data-keeps-escape`, such as the improved prompt
  // offered beside the draft, where Escape keeps the draft. In the empty
  // message box Escape would stop the run, and this layer closes first, as it
  // does for an Escape from outside every field.
  useEffect(() => {
    if (!inspector) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (!isFreshEscape(event)) return;
      const target = event.target instanceof Element ? event.target : null;
      if (
        target?.closest(
          `${KEYBOARD_INPUT_SELECTOR}, ${OTHER_DIALOG}, [role="menu"], [data-keeps-escape], #job-workspace-pane`,
        ) &&
        !isEmptyMessageBoxEscape(event)
      ) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      closeInspector();
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [closeInspector, inspector]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest(OTHER_DIALOG)) return;
      if (!matchesShortcut(event, shortcuts.workspace)) return;
      event.preventDefault();
      event.stopPropagation();
      if (!event.repeat) toggleWorkspace();
    };
    // Capture before terminal/editor handlers consume the chord or send Ctrl+J to the shell.
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [toggleWorkspace, shortcuts.workspace]);

  return {
    /** The turn the panels were opened for. */
    job,
    /** The conversation's turn rows. */
    threadJobs,
    workspaceShortcut: shortcuts.workspace,
    workspaceScope,
    tab,
    setTab,
    subagent,
    setSubagent,
    setSubagentFilter,
    workspaceOpen,
    setWorkspaceOpen,
    workspaceFullScreen,
    toggleWorkspaceFullScreen,
    workspaceTabs,
    workspaceTab,
    workspaceInitialized,
    gitInitialized,
    terminalInitialized,
    filesInitialized,
    wideLayout,
    subagentsOpen,
    setSubagentsOpen,
    subagentPane,
    activityPane,
    activityOpen,
    setActivityOpen,
    activityToggleRef,
    inspector,
    setInspector,
    focusJobId,
    setFocusJobId,
    trajectoryQuery,
    setTrajectoryQuery,
    stepFilter,
    setStepFilter,
    trajectoryContext,
    getTrajectorySteps,
    trajectorySteps,
    /** Whether `trajectorySteps` holds the built steps: the Trajectory tab or inspector is open. */
    trajectoryBuilt,
    requestedFile,
    signInRequest,
    requestSignIn,
    signInRequestHandled,
    recordedFile,
    setRecordedFile,
    workspacePane,
    inspectorPane,
    layoutContainerRef,
    openWorkspace,
    openWorkspaceFile,
    openRecordedFile,
    addSideChat,
    closeSideChat,
    toggleWorkspace,
    closeInspector,
    selectStep,
    openContextPoint,
    openContextView,
    inspectTranscriptEvent,
    openRun,
    selectInspectorTab,
  };
}

export type JobDetailPanels = ReturnType<typeof useJobDetailPanels>;
