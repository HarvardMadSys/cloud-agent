'use client';

import type { AgentJobApi } from '@/lib/api/agents';
import type { Trajectory } from '@/lib/trajectory/trajectory';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { RecordedFileSelection } from '../conversation/recordedTurnOutputs';
import {
  normalizeStepTab,
  type InspectorSelection,
  type RunTab,
  type StepTab,
} from '../trajectory/trajectoryInspectorTabs';
import { createStepsReader, type TrajectoryStep } from '../trajectory/trajectorySteps';
import type { AgentJob, ToolUseEvent } from '../types';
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
import { OTHER_DIALOG, useWideLayout } from './narrowSheet';
import { useKeyboardShortcuts } from '@/components/features/settings/keyboardShortcutPreferences';
import { KEYBOARD_INPUT_SELECTOR, isFreshEscape, matchesShortcut } from '@/lib/keyboardShortcuts';

export const WORKSPACE_WIDTH_STORAGE_KEY = 'agents.workspace.width';
const TRANSCRIPT_MIN_WIDTH = 400;
const TRAJECTORY_MIN_WIDTH = 420;

type ConversationView = 'chat' | 'trajectory' | 'context';

/** A delegated agent, named by the turn that started it and its overview key. */
export interface SubagentTarget {
  jobId: string;
  key: string;
}

const EMPTY_TRAJECTORY_STEPS: TrajectoryStep[] = [];

function focusedElement(): HTMLElement | null {
  const active = document.activeElement;
  return active instanceof HTMLElement ? active : null;
}

/** Whether the open workspace fills the window. Closing it gives the page back. */
function useWorkspaceFullScreen(workspaceOpen: boolean) {
  const [fullScreen, setFullScreen] = useState(false);
  useEffect(() => {
    if (!workspaceOpen) setFullScreen(false);
  }, [workspaceOpen]);
  const toggle = useCallback(() => setFullScreen((current) => !current), []);
  return [workspaceOpen && fullScreen, toggle] as const;
}

/** Owns the mutually exclusive workspace and inspector, their focus, and retained panels. */
export function useJobDetailPanels({
  job,
  userId,
  trajectory,
  threadJobs,
  loading = false,
}: {
  job: AgentJob;
  userId?: string;
  trajectory: Trajectory;
  threadJobs: AgentJobApi[];
  loading?: boolean;
}) {
  const [shortcuts] = useKeyboardShortcuts(userId);
  const [tab, setTab] = useState<ConversationView>('chat');
  // Context insights link a conversation straight to its Context view.
  useEffect(() => {
    if (opensContext(window.location.search)) setTab('context');
  }, []);
  // The subagent being read; without one, Chat and the trajectory show the whole conversation.
  const [subagent, setSubagent] = useState<SubagentTarget | null>(null);
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [workspaceFullScreen, toggleWorkspaceFullScreen] = useWorkspaceFullScreen(workspaceOpen);
  // The subagent pane shows unless the reader closed it in this conversation.
  const [subagentsOpen, setSubagentsOpen] = useState(true);
  const workspaceTriggerRef = useRef<HTMLElement | null>(null);
  const focusWorkspaceRef = useRef(false);
  const wideLayout = useWideLayout();
  const [activityOpen, setActivityOpen] = useState(false);
  const activityToggleRef = useRef<HTMLButtonElement>(null);
  const workspaceTabs = useWorkspaceTabs(userId, job, threadJobs);
  const workspaceTab = workspaceTabs.selected;
  // Mount a panel only when first used, then retain it while hidden so closing the workspace
  // preserves terminals, file previews, and side chat drafts.
  const [initializedTabs, setInitializedTabs] = useState<ReadonlySet<WorkspaceTab>>(
    () => new Set(),
  );
  const workspaceInitialized = workspaceOpen || initializedTabs.size > 0;
  const isInitialized = (tab: WorkspaceTab) =>
    (workspaceOpen && workspaceTab === tab) || initializedTabs.has(tab);
  useEffect(() => {
    if (!workspaceOpen) return;
    setInitializedTabs((current) =>
      current.has(workspaceTab) ? current : new Set(current).add(workspaceTab),
    );
  }, [workspaceOpen, workspaceTab]);
  // The workspace and the step inspector take turns in the same right region.
  const [inspector, setInspector] = useState<InspectorSelection | null>(null);
  const focusInspectorRef = useRef(false);
  const [trajectoryQuery, setTrajectoryQuery] = useState('');
  const [stepFilter, setStepFilter] = useState<StepFilter | null>(null);
  const [focusJobId, setFocusJobId] = useState<string | null>(null);
  const inspectorTriggerRef = useRef<HTMLElement | null>(null);
  const readSteps = useMemo(createStepsReader, []);
  // There can be many, so they are read only while something shows them.
  const getTrajectorySteps = useMemo(() => {
    let steps: TrajectoryStep[] | undefined;
    return () => {
      steps ??= readSteps(trajectory, threadJobs);
      return steps;
    };
  }, [readSteps, trajectory, threadJobs]);
  const trajectoryBuilt = tab === 'trajectory' || inspector !== null;
  const trajectorySteps = trajectoryBuilt ? getTrajectorySteps() : EMPTY_TRAJECTORY_STEPS;
  const [requestedFile, setRequestedFile] = useState<{ path: string; token: number } | null>(null);
  const [recordedFile, setRecordedFile] = useState<RecordedFileSelection | null>(null);
  const workspacePane = useResizablePane({
    storageKey: WORKSPACE_WIDTH_STORAGE_KEY,
    defaultWidth: 560,
    minWidth: 360,
    maxWidth: 1200,
    side: 'end',
    maxViewportFraction: 0.75,
    siblingMinWidth: TRANSCRIPT_MIN_WIDTH,
  });
  const inspectorPane = useResizablePane({
    storageKey: 'agents.inspector.width',
    defaultWidth: 400,
    minWidth: 320,
    maxWidth: 640,
    side: 'end',
    maxViewportFraction: 0.6,
    siblingMinWidth: TRAJECTORY_MIN_WIDTH,
  });
  const subagentPane = useResizablePane({
    storageKey: 'agents.subagents.width',
    defaultWidth: 420,
    minWidth: 320,
    maxWidth: 1200,
    side: 'end',
    maxViewportFraction: 0.6,
    siblingMinWidth: TRANSCRIPT_MIN_WIDTH,
  });
  const activityPane = useResizablePane({
    storageKey: 'agents.activity.width',
    defaultWidth: 360,
    minWidth: 300,
    maxWidth: 640,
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

  // Transcript links and retained workspace panels hold these actions, so they keep one identity
  // and read the latest state through this ref.
  const latest = useRef({ workspaceOpen, workspaceTabs });
  latest.current = { workspaceOpen, workspaceTabs };

  const openWorkspace = useCallback((tab: WorkspaceTab) => {
    const { workspaceOpen, workspaceTabs } = latest.current;
    if (!workspaceOpen) workspaceTriggerRef.current = focusedElement();
    focusWorkspaceRef.current = true;
    setRecordedFile(null);
    workspaceTabs.select(tab);
    setWorkspaceOpen(true);
    setInspector(null);
  }, []);

  const openWorkspaceFile = useCallback(
    (path: string) => {
      setRequestedFile((current) => ({ path, token: (current?.token ?? 0) + 1 }));
      openWorkspace('files');
    },
    [openWorkspace],
  );

  // A sign-in the page asked for: the Terminal tab starts the agent's own login once, then clears
  // the request.
  const signInRequests = useRef(0);
  const [signInRequest, setSignInRequest] = useState<number>();
  const requestSignIn = useCallback(() => {
    signInRequests.current += 1;
    setSignInRequest(signInRequests.current);
    openWorkspace('terminal');
    // It may open by itself while its owner types: their box keeps focus, unless the tab hides it.
    const typing = focusedElement()?.closest(KEYBOARD_INPUT_SELECTOR);
    if (typing && !typing.closest('#job-workspace-pane')) focusWorkspaceRef.current = false;
  }, [openWorkspace]);
  const signInRequestHandled = useCallback((request: number) => {
    setSignInRequest((current) => (current === request ? undefined : current));
  }, []);

  const openRecordedFile = useCallback(
    (selection: RecordedFileSelection) => {
      openWorkspace('git');
      setRecordedFile(selection);
    },
    [openWorkspace],
  );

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
      workspaceTriggerRef.current = focusedElement();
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
    // On a narrow screen the page behind the inspector's sheet is inert until the next commit.
    window.requestAnimationFrame(() => {
      if (trigger && document.contains(trigger)) trigger.focus();
      else if (trigger) activityToggleRef.current?.focus();
    });
  }, []);

  // Remember what opened the panel so closing it can hand focus back.
  const rememberInspectorTrigger = useCallback(() => {
    const active = focusedElement();
    if (!active?.closest('#job-inspector-pane')) inspectorTriggerRef.current = active;
    focusInspectorRef.current = true;
  }, []);

  useEffect(() => {
    if (!inspector || !focusInspectorRef.current) return;
    focusInspectorRef.current = false;
    // By its marker: its label is in the reader's language.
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

  // Every call's row holds this action, so it keeps one identity.
  const latestSelectStep = useRef(selectStep);
  latestSelectStep.current = selectStep;
  const inspectCall = useCallback(({ spanId }: ToolUseEvent) => {
    if (spanId) latestSelectStep.current(spanId);
  }, []);

  const openRun = useCallback(
    (jobId: string, turnNo: number, tab: RunTab = 'overview') => {
      rememberInspectorTrigger();
      setWorkspaceOpen(false);
      setInspector({ kind: 'run', jobId, turnNo, tab });
      setTab('trajectory');
      setFocusJobId(jobId);
    },
    [rememberInspectorTrigger, setWorkspaceOpen],
  );

  const openMeasurements = useCallback(
    (jobId: string, turnNo: number) => openRun(jobId, turnNo, 'measurements'),
    [openRun],
  );

  // The Context view names a request by its stored event, which no step does, so its turn opens.
  const openContextPoint = useCallback(
    ({ jobId, turnNo }: { jobId: string; turnNo: number }) => openRun(jobId, turnNo),
    [openRun],
  );

  useStepLink({
    inspector,
    steps: trajectorySteps,
    complete: trajectoryBuilt && !loading,
    openTrajectory: () => setTab('trajectory'),
    selectStep,
  });

  const openContextView = useCallback(() => setTab('context'), []);

  // `value` is `[jobId, key]` as JSON, or empty.
  const setSubagentFilter = useCallback((value: string) => {
    if (!value) {
      setSubagent(null);
      return;
    }
    const [jobId, key] = JSON.parse(value) as [string, string];
    setSubagent({ jobId, key });
  }, []);

  const selectInspectorTab = useCallback((next: StepTab | RunTab) => {
    setInspector((current) => current && ({ ...current, tab: next } as InspectorSelection));
  }, []);

  // Returning to Chat closes details selected from the trajectory.
  useEffect(() => {
    if (tab !== 'chat') return;
    setInspector(null);
    setFocusJobId(null);
  }, [tab]);

  // Escape closes this layer only. Controls that consume Escape themselves keep it, and so does an
  // element marked `data-keeps-escape`. In the empty message box Escape would stop the run, so this
  // layer closes first.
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
    job,
    threadJobs,
    workspaceShortcut: shortcuts.workspace,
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
    gitInitialized: isInitialized('git'),
    terminalInitialized: isInitialized('terminal'),
    filesInitialized: isInitialized('files'),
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
    getTrajectorySteps,
    trajectorySteps,
    /** Whether `trajectorySteps` holds the built steps. */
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
    inspectCall,
    openRun,
    openMeasurements,
    selectInspectorTab,
  };
}

export type JobDetailPanels = ReturnType<typeof useJobDetailPanels>;
