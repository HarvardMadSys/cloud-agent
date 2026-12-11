'use client';

import { useT } from '@/components/providers';
import type {
  AgentConfigApi,
  AgentJobApi,
  AgentJobEventApi,
  AgentThreadEventApi,
} from '@/lib/api/agents';
import { KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';
import {
  memo,
  useCallback,
  useRef,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { WorkspaceEnvironment } from '../environment/WorkspaceEnvironment';
import { chatSignIn } from '../composer/providedModels';
import { PaneResizer } from '../PaneResizer';
import type { RecordedFileSelection } from '../conversation/recordedTurnOutputs';
import type { AgentJob } from '../types';
import type { SideChatTab, WorkspaceTab } from '../workspace/useWorkspaceTabs';
import { WorkspaceTabBar } from '../workspace/WorkspaceTabBar';
import { GitPanel } from './GitPanel';
import {
  RecordedDiffPanel,
  SideChat,
  TerminalWorkspace,
  TrajectoryInspector,
  WorkspaceFiles,
} from './LazyPanels';
import type { JobDetailPanels } from './useJobDetailPanels';

/** Everything the workspace panels read from the turn. */
const WORKSPACE_JOB_FIELDS = [
  'id',
  'threadId',
  'turnNo',
  'state',
  'archivedAt',
  'repo',
  'branch',
  'baseRef',
  'baseSha',
  'prUrl',
  'diffFiles',
  'diffFileDetails',
  'workspaceGitChanges',
  'workspaceGitRevision',
  'workspaceGitMetadataPending',
  'workspaceGitAvailable',
  'sandboxId',
  'workspaceShared',
  'model',
  'modelConnectionId',
  'reasoningEffort',
  'runtime',
  'conversationState',
] as const;

type WorkspaceJob = Pick<AgentJob, (typeof WORKSPACE_JOB_FIELDS)[number]>;

/**
 * The turn as the workspace panels see it: the same object until one of their
 * fields changes. The page receives a new job for every streamed event, and a
 * retained diff, file preview or side chat has nothing new to draw for most.
 */
function useWorkspaceJob(job: AgentJob): WorkspaceJob {
  const previous = useRef<WorkspaceJob | null>(null);
  const current = previous.current;
  if (current && WORKSPACE_JOB_FIELDS.every((field) => Object.is(current[field], job[field]))) {
    return current;
  }
  const next = Object.fromEntries(
    WORKSPACE_JOB_FIELDS.map((field) => [field, job[field]]),
  ) as WorkspaceJob;
  previous.current = next;
  return next;
}

/**
 * Whether an Escape in the workspace is the reader's way out of it. A field, a
 * dialog, a menu and a terminal each have their own use for Escape, and a
 * control that already used this one (the narrow file view going back to its
 * list, a side chat stopping its run) has prevented it.
 */
function leavesWorkspace(event: ReactKeyboardEvent<HTMLElement>): boolean {
  if (event.key !== 'Escape' || event.repeat || event.defaultPrevented) return false;
  const target = event.target instanceof Element ? event.target : null;
  return !target?.closest(`${KEYBOARD_INPUT_SELECTOR}, [role="dialog"], [role="menu"], .xterm`);
}

/**
 * The workspace's tabs. They stay mounted while the workspace is closed, which
 * is what keeps terminals, previews, side chat drafts and scroll positions, so
 * they are drawn again only when something they show changes: not for every
 * keystroke and streamed event on the page.
 */
function WorkspacePanelsView({
  job,
  userId,
  config,
  threadJobs,
  workspaceKey,
  open,
  fullScreen,
  tab,
  chats,
  gitInitialized,
  terminalInitialized,
  filesInitialized,
  requestedPath,
  requestToken,
  recordedFile,
  terminalWorkspaceReady,
  signInRequest,
  onSignInRequestHandled,
  onSignedIn,
  onSelect,
  onAddChat,
  onCloseChat,
  onBack,
  onToggleFullScreen,
  onCloseRecordedFile,
  onReview,
  onWatchPr,
}: {
  job: WorkspaceJob;
  userId?: string;
  config: AgentConfigApi | null;
  threadJobs: AgentJobApi[];
  workspaceKey: string;
  open: boolean;
  fullScreen: boolean;
  tab: WorkspaceTab;
  chats: SideChatTab[];
  gitInitialized: boolean;
  terminalInitialized: boolean;
  filesInitialized: boolean;
  requestedPath?: string;
  requestToken?: number;
  recordedFile: RecordedFileSelection | null;
  terminalWorkspaceReady: boolean;
  /** A sign-in the page asked this workspace's Terminal tab to start. */
  signInRequest?: number;
  onSignInRequestHandled: (request: number) => void;
  /** A sign-in in the Terminal tab succeeded. */
  onSignedIn: () => void;
  onSelect: (tab: WorkspaceTab) => void;
  onAddChat: () => WorkspaceTab;
  onCloseChat: (id: SideChatTab['id']) => WorkspaceTab;
  onBack: () => void;
  onToggleFullScreen: () => void;
  onCloseRecordedFile: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
}) {
  const t = useT();
  const isArchived = Boolean(job.archivedAt);
  return (
    <>
      <WorkspaceTabBar
        key={`${userId}:${job.threadId}`}
        selected={tab}
        chats={chats}
        diffCount={job.diffFiles.length}
        onSelect={onSelect}
        onAdd={onAddChat}
        onClose={onCloseChat}
        onBack={onBack}
        fullScreen={fullScreen}
        onToggleFullScreen={onToggleFullScreen}
      />
      <div
        id="workspace-panel-environment"
        role="tabpanel"
        aria-labelledby="workspace-tab-environment"
        hidden={tab !== 'environment'}
        className="min-h-0 flex-1 overflow-y-auto"
      >
        {tab === 'environment' && (
          <WorkspaceEnvironment
            key={job.threadId}
            jobId={job.id}
            repo={job.repo}
            onTerminal={() => onSelect('terminal')}
            visible={open}
          />
        )}
      </div>
      <div
        id="workspace-panel-git"
        role="tabpanel"
        aria-labelledby="workspace-tab-git"
        hidden={tab !== 'git'}
        className="min-h-0 flex-1 overflow-y-auto p-5"
      >
        {!gitInitialized ? null : recordedFile ? (
          <RecordedDiffPanel
            selection={recordedFile}
            turnNo={
              threadJobs.find((turn) => turn.id === recordedFile.jobId)?.turn_no ?? job.turnNo
            }
            onClose={onCloseRecordedFile}
          />
        ) : (
          <GitPanel
            job={job}
            active={open && tab === 'git'}
            onReview={onReview}
            onWatchPr={onWatchPr}
          />
        )}
      </div>
      <div
        id="workspace-panel-terminal"
        role="tabpanel"
        aria-labelledby="workspace-tab-terminal"
        hidden={tab !== 'terminal'}
        className="min-h-0 flex-1 p-3"
      >
        {terminalInitialized ? (
          isArchived ? (
            <p className="p-4 text-sm text-gray-500 dark:text-gray-400">
              {t('sessionArchive.terminal')}
            </p>
          ) : (
            // Keyed by the chat, not the turn: every turn shares the one
            // workspace, and a new turn must not tear its terminals down.
            <TerminalWorkspace
              key={workspaceKey}
              jobId={job.id}
              workspaceKey={workspaceKey}
              active={open && tab === 'terminal'}
              ready={terminalWorkspaceReady}
              signIn={chatSignIn(config, job.modelConnectionId, job.runtime)}
              signInRequest={signInRequest}
              onSignInRequestHandled={onSignInRequestHandled}
              onSignedIn={onSignedIn}
            />
          )
        ) : null}
      </div>
      <div
        id="workspace-panel-files"
        role="tabpanel"
        aria-labelledby="workspace-tab-files"
        hidden={tab !== 'files'}
        className="min-h-0 flex-1 overflow-y-auto p-5"
      >
        {filesInitialized ? (
          <WorkspaceFiles
            key={workspaceKey}
            job={job}
            active={open && tab === 'files'}
            requestedPath={requestedPath}
            requestToken={requestToken}
            fill={fullScreen}
          />
        ) : null}
      </div>
      {chats.map((chat) => (
        <div
          key={chat.id}
          id={`workspace-panel-${chat.id}`}
          data-side-chat-id={chat.id}
          role="tabpanel"
          aria-labelledby={`workspace-tab-${chat.id}`}
          hidden={tab !== chat.id}
          className="min-h-0 flex-1"
        >
          <SideChat
            tab={chat}
            sourceJob={job}
            sourceJobs={threadJobs}
            userId={userId}
            config={config}
            active={open && tab === chat.id}
          />
        </div>
      ))}
    </>
  );
}

const WorkspacePanels = memo(WorkspacePanelsView);

/** The workspace's region: a resizable column beside the conversation, or the whole window. */
function WorkspacePane({
  open,
  fullScreen,
  width,
  onExitFullScreen,
  onClose,
  children,
}: {
  open: boolean;
  fullScreen: boolean;
  width: number;
  onExitFullScreen: () => void;
  /** Close the pane beside the conversation, giving focus back to what opened it. */
  onClose: () => void;
  children: ReactNode;
}) {
  const t = useT();
  return (
    <aside
      id="job-workspace-pane"
      role="region"
      aria-label={t('workspace.region')}
      hidden={!open}
      data-full-screen={fullScreen || undefined}
      // In full screen a click on text keeps focus in the pane, where its
      // Escape is handled, and the Escape that leaves is no stop for the run.
      tabIndex={fullScreen ? -1 : undefined}
      // The pane is a layer like any other: Escape closes it first, one step
      // at a time (full screen, then the pane), and never also reaches the
      // run's Stop, which takes only an Escape from outside every panel.
      onKeyDown={(event) => {
        if (!leavesWorkspace(event)) return;
        event.preventDefault();
        if (fullScreen) onExitFullScreen();
        else onClose();
      }}
      style={{ '--job-workspace-width': `${width}px` } as CSSProperties}
      className={`${open ? 'flex' : 'hidden'} min-h-0 min-w-0 flex-col overflow-hidden bg-white dark:bg-gray-900 ${
        // Above the page's header, sidebar and conversation; below its
        // dialogs, menus and notices, which may open from inside.
        fullScreen
          ? 'fixed inset-0 z-40 outline-none'
          : 'h-full lg:w-[var(--job-workspace-width)] lg:shrink-0'
      }`}
    >
      {children}
    </aside>
  );
}

export function JobDetailSidePanels({
  panels,
  job,
  userId,
  config,
  events,
  threadJobs,
  terminalWorkspaceReady,
  onReview,
  onWatchPr,
  onSignedIn,
}: {
  panels: JobDetailPanels;
  job: AgentJob;
  userId?: string;
  config: AgentConfigApi | null;
  events: (AgentJobEventApi | AgentThreadEventApi)[];
  threadJobs: AgentJobApi[];
  terminalWorkspaceReady: boolean;
  onReview?: () => void;
  onWatchPr?: () => void;
  /** A sign-in in the chat's Terminal tab succeeded. */
  onSignedIn?: () => void;
}) {
  const t = useT();
  const {
    workspaceOpen,
    workspaceFullScreen,
    toggleWorkspaceFullScreen,
    workspacePane,
    workspaceScope,
    workspaceInitialized,
    workspaceTab,
    workspaceTabs,
    openWorkspace,
    addSideChat,
    closeSideChat,
    toggleWorkspace,
    recordedFile,
    setRecordedFile,
    gitInitialized,
    terminalInitialized,
    filesInitialized,
    requestedFile,
    signInRequest,
    signInRequestHandled,
    inspector,
    inspectorPane,
    trajectorySteps,
    trajectoryQuery,
    setTrajectoryQuery,
    selectInspectorTab,
    selectStep,
    closeInspector,
  } = panels;
  const workspaceJob = useWorkspaceJob(job);
  // The page's actions are new on every render. The retained panels hold
  // these instead, which call the latest and keep one identity while offered.
  const actions = useRef({ onReview, onWatchPr, onSignedIn });
  actions.current = { onReview, onWatchPr, onSignedIn };
  const review = useCallback(() => actions.current.onReview?.(), []);
  const watchPr = useCallback(() => actions.current.onWatchPr?.(), []);
  const signedIn = useCallback(() => actions.current.onSignedIn?.(), []);
  const closeRecordedFile = useCallback(() => setRecordedFile(null), [setRecordedFile]);
  const requested = requestedFile?.scope === workspaceScope ? requestedFile : null;
  const signInAsked = signInRequest?.scope === workspaceScope ? signInRequest.token : undefined;
  return (
    <>
      {workspaceOpen && !workspaceFullScreen ? (
        <PaneResizer
          pane={workspacePane}
          label={t('workspace.resize')}
          controls="job-workspace-pane"
          className="hidden lg:block"
        />
      ) : null}

      <WorkspacePane
        key={workspaceScope}
        open={workspaceOpen}
        fullScreen={workspaceFullScreen}
        width={workspacePane.width}
        onExitFullScreen={toggleWorkspaceFullScreen}
        onClose={toggleWorkspace}
      >
        {workspaceInitialized ? (
          <WorkspacePanels
            job={workspaceJob}
            userId={userId}
            config={config}
            threadJobs={threadJobs}
            workspaceKey={workspaceScope}
            open={workspaceOpen}
            fullScreen={workspaceFullScreen}
            tab={workspaceTab}
            chats={workspaceTabs.chats}
            gitInitialized={gitInitialized}
            terminalInitialized={terminalInitialized}
            filesInitialized={filesInitialized}
            requestedPath={requested?.path}
            requestToken={requested?.token}
            recordedFile={recordedFile}
            terminalWorkspaceReady={terminalWorkspaceReady}
            signInRequest={signInAsked}
            onSignInRequestHandled={signInRequestHandled}
            onSignedIn={signedIn}
            onSelect={openWorkspace}
            onAddChat={addSideChat}
            onCloseChat={closeSideChat}
            onBack={toggleWorkspace}
            onToggleFullScreen={toggleWorkspaceFullScreen}
            onCloseRecordedFile={closeRecordedFile}
            onReview={onReview ? review : undefined}
            onWatchPr={onWatchPr ? watchPr : undefined}
          />
        ) : null}
      </WorkspacePane>

      {inspector ? (
        <PaneResizer
          pane={inspectorPane}
          label={t('stepDetails.resize')}
          controls="job-inspector-pane"
          className="hidden lg:block"
        />
      ) : null}

      <aside
        id="job-inspector-pane"
        role="region"
        aria-label={t(inspector?.kind === 'run' ? 'stepDetails.runDetails' : 'stepDetails.title')}
        hidden={!inspector}
        style={{ '--job-inspector-width': `${inspectorPane.width}px` } as CSSProperties}
        className={`${
          inspector ? 'flex' : 'hidden'
        } h-full min-h-0 min-w-0 flex-col overflow-hidden border-l border-gray-200 bg-white dark:border-white/10 dark:bg-gray-900 lg:w-[var(--job-inspector-width)] lg:shrink-0`}
      >
        {inspector ? (
          <TrajectoryInspector
            selection={inspector}
            steps={trajectorySteps}
            events={events}
            jobs={threadJobs}
            currentJob={job}
            query={trajectoryQuery}
            onClearQuery={() => setTrajectoryQuery('')}
            onSelectTab={selectInspectorTab}
            onSelectStep={selectStep}
            onClose={closeInspector}
            onOpenGitDiff={() => openWorkspace('git')}
          />
        ) : null}
      </aside>
    </>
  );
}
