'use client';

import type { AgentJobApi } from '@/lib/api/agents';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { RecordedFileSelection } from '../conversation/recordedTurnOutputs';
import {
  normalizeStepTab,
  type InspectorSelection,
  type RunTab,
  type StepTab,
} from '../trajectory/trajectoryInspectorTabs';
import {
  buildTrajectorySteps,
  type StoredEvent,
  type TrajectoryStep,
} from '../trajectory/trajectorySteps';
import { turnContextFromJobs } from '../trajectory/conversationSteps';
import type { AgentEvent, AgentJob } from '../types';
import { useResizablePane } from '../useResizablePane';
import { useSidePane } from './useSidePane';
import { useStepLink } from './useStepLink';
import type { StepFilter } from '../trajectory/trajectoryNavigation';
import {
  useWorkspaceTabs,
  type SideChatTab,
  type WorkspaceTab,
} from '../workspace/useWorkspaceTabs';
import { opensContext } from '../context/contextPresent';
import { useBackCloses } from '@/lib/backCloses';
import { usePhone } from '@/lib/phoneScreen';
import { useEscape } from '@/components/ui/escapeLayers';
import { isEmptyMessageBoxEscape } from './escapeStopsRun';
import { OTHER_DIALOG, useWideLayout } from './narrowSheet';
import { useKeyboardShortcuts } from '@/lib/keyboardShortcutPreferences';
import { KEYBOARD_INPUT_SELECTOR, matchesShortcut } from '@/lib/keyboardShortcuts';

export const WORKSPACE_WIDTH_STORAGE_KEY = 'agents.workspace.width';
const TRANSCRIPT_MIN_WIDTH = 400;
const TRAJECTORY_MIN_WIDTH = 420;

export type TaskView = 'trajectory' | 'context';
type ConversationView = 'chat' | TaskView;
const VIEWS: ReadonlySet<string> = new Set(['chat', 'trajectory', 'context']);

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

/** What the pane under the workspace and the inspector lists. */
export type ActivityKind = 'todos' | 'subagents';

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
  events: StoredEvent[];
  threadJobs: AgentJobApi[];
  eventsLoading?: boolean;
}) {
  const [shortcuts] = useKeyboardShortcuts(userId);
  const [tab, setTab] = useState<ConversationView>('chat');
  useBackCloses(tab !== 'chat', () => setTab('chat'));
  /** On a phone the other views are pages over Chat, which stays as it was. */
  const phone = usePhone();
  const partPage = phone && tab !== 'chat' ? tab : null;
  // Context insights link a conversation straight to its Context view.
  useEffect(() => {
    if (opensContext(window.location.search)) setTab('context');
  }, []);
  // The subagent being read; without one, Chat and the trajectory show the whole conversation.
  const [subagent, setSubagent] = useState<SubagentTarget | null>(null);
  const {
    workspaceOpen,
    workspaceFullScreen,
    inspector,
    showWorkspace,
    toggleWorkspaceFullScreen,
    showInspector,
    closeSidePane,
  } = useSidePane();
  // The subagent pane shows unless the reader closed it in this conversation.
  const [subagentsOpen, setSubagentsOpen] = useState(true);
  const workspaceTriggerRef = useRef<HTMLElement | null>(null);
  const focusWorkspaceRef = useRef(false);
  const wideLayout = useWideLayout();
  // It lies under the side pane and shows again once that closes, so it is a state of its own.
  const [activity, setActivity] = useState<ActivityKind | null>(null);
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
  // The projection can be large, so build it only while a reader uses the trajectory or details.
  const getTrajectorySteps = useMemo(() => {
    let steps: TrajectoryStep[] | undefined;
    return () => {
      steps ??= buildTrajectorySteps(events, trajectoryContext);
      return steps;
    };
  }, [events, trajectoryContext]);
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

  const openWorkspace = useCallback(
    (tab: WorkspaceTab) => {
      const { workspaceOpen, workspaceTabs } = latest.current;
      if (!workspaceOpen) workspaceTriggerRef.current = focusedElement();
      focusWorkspaceRef.current = true;
      setRecordedFile(null);
      workspaceTabs.select(tab);
      showWorkspace();
    },
    [showWorkspace],
  );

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

  const addSideChat = useCallback(
    (kept?: Omit<SideChatTab, 'number'>) => latest.current.workspaceTabs.add(kept),
    [],
  );
  const closeSideChat = useCallback(
    (id: SideChatTab['id']) => latest.current.workspaceTabs.close(id),
    [],
  );

  const toggleWorkspace = useCallback(() => {
    if (workspaceOpen) {
      closeSidePane('workspace');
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
      showWorkspace();
    }
  }, [workspaceOpen, showWorkspace, closeSidePane]);

  useBackCloses(workspaceOpen, toggleWorkspace);

  useEffect(() => {
    if (!workspaceOpen || !focusWorkspaceRef.current) return;
    focusWorkspaceRef.current = false;
    document.getElementById(`workspace-tab-${workspaceTab}`)?.focus();
  }, [workspaceOpen, workspaceTab, requestedFile?.token, recordedFile]);

  const closeInspector = useCallback(() => {
    closeSidePane('inspector');
    setFocusJobId(null);
    const trigger = inspectorTriggerRef.current;
    inspectorTriggerRef.current = null;
    // On a narrow screen the page behind the inspector's sheet is inert until the next commit.
    window.requestAnimationFrame(() => {
      if (trigger && document.contains(trigger)) trigger.focus();
      else if (trigger) activityToggleRef.current?.focus();
    });
  }, [closeSidePane]);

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
      showInspector((shown) => {
        const keepTab = shown?.kind === 'step' && shown.stepKey === stepKey;
        const tab: StepTab = keepTab ? shown.tab : 'summary';
        return { kind: 'step', stepKey, tab: step ? normalizeStepTab(step, tab) : 'summary' };
      });
    },
    [rememberInspectorTrigger, showInspector, getTrajectorySteps],
  );

  // Every inspectable transcript row holds this action, so it keeps one identity and reads the
  // latest steps when used.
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
    // A call's record is also one of the message that made it, whose step comes first; a chip names
    // the call, so its own step opens.
    const step =
      (event.kind === 'tool_use'
        ? steps.find((candidate) => candidate.kind === 'tool' && holds(candidate))
        : undefined) ?? steps.find(holds);
    if (step) selectStep(step.key);
  }, []);

  const openRun = useCallback(
    (jobId: string, turnNo: number, tab: RunTab = 'overview') => {
      rememberInspectorTrigger();
      showInspector(() => ({ kind: 'run', jobId, turnNo, tab }));
      setTab('trajectory');
      setFocusJobId(jobId);
    },
    [rememberInspectorTrigger, showInspector],
  );

  const openMeasurements = useCallback(
    (jobId: string, turnNo: number) => openRun(jobId, turnNo, 'measurements'),
    [openRun],
  );

  // The Context view names a request by its stored event: open its step when this page has read
  // that event, else its turn.
  const openContextPoint = useCallback(
    ({ jobId, turnNo, eventId }: { jobId: string; turnNo: number; eventId: number | null }) => {
      const holds = (candidate: TrajectoryStep) =>
        candidate.jobId === jobId &&
        // The setup step gathers records that each have a step of their own.
        !candidate.setup &&
        candidate.sourceEvents.some((event) => event.id === eventId);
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

  useStepLink({
    inspector,
    steps: trajectorySteps,
    complete: trajectoryBuilt && !eventsLoading,
    openTrajectory: () => setTab('trajectory'),
    selectStep,
  });

  /** For a phone's sheet: one part of the task takes another's place over the conversation. */
  const openPart = useCallback(
    (part: ConversationView | WorkspaceTab) => {
      if (VIEWS.has(part)) {
        closeSidePane('workspace');
        setTab(part as ConversationView);
      } else {
        setTab('chat');
        openWorkspace(part as WorkspaceTab);
      }
    },
    [closeSidePane, openWorkspace],
  );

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

  const selectInspectorTab = useCallback(
    (next: StepTab | RunTab) => {
      showInspector((shown) => shown && ({ ...shown, tab: next } as InspectorSelection));
    },
    [showInspector],
  );

  // These two take the region from whichever pane has it.
  const showActivity = useCallback(
    (kind: ActivityKind) => {
      closeSidePane();
      setFocusJobId(null);
      setActivity(kind);
    },
    [closeSidePane],
  );
  const hideActivity = useCallback(() => setActivity(null), []);
  const showSubagents = useCallback(() => {
    closeSidePane();
    setActivity(null);
    setSubagentsOpen(true);
  }, [closeSidePane]);

  // Returning to Chat closes details selected from the trajectory.
  useEffect(() => {
    if (tab !== 'chat') return;
    closeSidePane('inspector');
    setFocusJobId(null);
  }, [tab, closeSidePane]);

  useBackCloses(inspector !== null, closeInspector);
  // A field keeps its Escape, except the empty message box, where the key would stop the run.
  useEscape(inspector !== null, 'pane', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const kept = `${KEYBOARD_INPUT_SELECTOR}, ${OTHER_DIALOG}, [role="menu"], #job-workspace-pane`;
    if (target?.closest(kept) && !isEmptyMessageBoxEscape(event)) return false;
    closeInspector();
    return undefined;
  });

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
    /** What the page's one column shows, under any page over it. */
    phone,
    column: phone ? 'chat' : tab,
    partPage,
    openPart,
    subagent,
    setSubagent,
    setSubagentFilter,
    workspaceOpen,
    showWorkspace,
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
    showSubagents,
    subagentPane,
    activityPane,
    activity,
    showActivity,
    hideActivity,
    activityToggleRef,
    inspector,
    focusJobId,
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
    inspectTranscriptEvent,
    openRun,
    openMeasurements,
    selectInspectorTab,
  };
}

export type JobDetailPanels = ReturnType<typeof useJobDetailPanels>;
