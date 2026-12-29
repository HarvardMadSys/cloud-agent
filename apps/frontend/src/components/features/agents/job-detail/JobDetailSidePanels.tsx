'use client';

import type { TranscriptPresentation } from '../conversation/transcriptPresentation';
import { useT } from '@/components/providers';
import type { AgentConfigApi, AgentJobApi } from '@/lib/api/agents';
import { useEscape } from '@/components/ui/escapeLayers';
import { KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';
import { usePhone } from '@/lib/phoneScreen';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';
import { memo, useCallback, useEffect, useRef, type CSSProperties, type ReactNode } from 'react';
import type { StoredEvent } from '../trajectory/trajectorySteps';
import { chatSignIn } from '@/components/features/agents/models/providedModels';
import { PANE_SEAM_PX, PaneResizer } from '../PaneResizer';
import type { RecordedFileSelection } from '../conversation/recordedTurnOutputs';
import type { AgentJob } from '../types';
import { useInspectorSteps, type ForkLineage } from '../fork/useForkLineage';
import type { SideChatTab, WorkspaceTab } from '../workspace/useWorkspaceTabs';
import { SideChatsMenu } from '../conversation/LazySideChatsMenu';
import { shownChangeCount } from '../workspace/changeCount';
import { changedFileCount } from '../workspace/workspaceGitMetadata';
import { workspaceMayHaveChanged } from '../workspace/workspaceGitNews';
import { WorkspaceTabBar } from '../workspace/WorkspaceTabBar';
import {
  FOOT_SHEET,
  FOOT_SHEET_ROOM,
  OTHER_DIALOG,
  PART_PAGE,
  SheetScrim,
  sheetRole,
  useNarrowLayout,
  usePartPage,
  useSheet,
} from './narrowSheet';
import {
  GitPanel,
  RecordedDiffPanel,
  SideChat,
  TerminalWorkspace,
  TrajectoryInspector,
  WorkspaceEnvironment,
  WorkspaceFiles,
} from './LazyPanels';
import type { JobDetailPanels } from './useJobDetailPanels';

const WORKSPACE_JOB_FIELDS = [
  'id',
  'threadId',
  'turnNo',
  'state',
  'archivedAt',
  'repo',
  'projectId',
  'projectName',
  'repositories',
  'workspacePullRequests',
  'workspacePrUrl',
  'branch',
  'baseRef',
  'baseSha',
  'prUrl',
  'diffFiles',
  'diffFileDetails',
  'workspaceChangeCount',
  'workspaceGitChanges',
  'workspaceGitRevision',
  'workspaceGitMetadataPending',
  'workspaceGitMetadataFailed',
  'workspaceGitAvailable',
  'workspaceGitTooLarge',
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
 * The turn as the workspace panels see it: the same object until one of their fields changes,
 * since the page receives a new job for every streamed event.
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

function TabPanel({
  tab,
  selected,
  page,
  className = '',
  children,
  ...rest
}: {
  tab: WorkspaceTab;
  selected: WorkspaceTab;
  /** A phone's page, which has no tabs. */
  page: boolean;
  className?: string;
  children: ReactNode;
  'data-side-chat-id'?: string;
}) {
  return (
    <div
      {...rest}
      id={`workspace-panel-${tab}`}
      role={page ? 'group' : 'tabpanel'}
      aria-labelledby={`workspace-tab-${tab}`}
      hidden={tab !== selected}
      className={`min-h-0 flex-1 ${className}`}
    >
      {children}
    </div>
  );
}

/**
 * The workspace's tabs, mounted while the workspace is closed and drawn again only when something
 * they show changes.
 */
function WorkspacePanelsView({
  job,
  userId,
  presentation,
  config,
  threadJobs,
  open,
  page,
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
  onOpenFile,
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
  /** The level of Chat, for the side chats too. */
  presentation?: TranscriptPresentation;
  config: AgentConfigApi | null;
  threadJobs: AgentJobApi[];
  open: boolean;
  /** On a phone each tab is a page, which the bar names. */
  page: boolean;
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
  onOpenFile: (path: string) => void;
  onAddChat: (kept?: Omit<SideChatTab, 'number'>) => WorkspaceTab;
  onCloseChat: (id: SideChatTab['id']) => WorkspaceTab;
  onBack: () => void;
  onToggleFullScreen: () => void;
  onCloseRecordedFile: () => void;
  onReview?: () => void;
  onWatchPr?: () => void;
}) {
  const t = useT();
  const isArchived = Boolean(job.archivedAt);
  const { threadId } = job;
  // No turn says that a command typed here changed a file, so leaving the terminals does.
  const inTerminal = open && tab === 'terminal' && !isArchived;
  useEffect(() => {
    if (!inTerminal) return undefined;
    return () => workspaceMayHaveChanged(threadId);
  }, [inTerminal, threadId]);
  return (
    <>
      {page ? null : (
        <WorkspaceTabBar
          selected={tab}
          chats={chats}
          diffCount={changedFileCount(job)}
          onSelect={onSelect}
          onAdd={onAddChat}
          onClose={onCloseChat}
          earlierChats={(focus) => (
            <SideChatsMenu
              threadId={threadId}
              userId={userId}
              shown={open}
              chats={chats}
              onOpen={(chat) => focus(onAddChat(chat))}
              onClose={onCloseChat}
            />
          )}
          onBack={onBack}
          fullScreen={fullScreen}
          onToggleFullScreen={onToggleFullScreen}
        />
      )}
      <TabPanel tab="environment" selected={tab} page={page} className={SCROLL_AREA}>
        {tab === 'environment' && (
          <WorkspaceEnvironment
            jobId={job.id}
            repo={job.repo}
            onTerminal={() => onSelect('terminal')}
            visible={open}
          />
        )}
      </TabPanel>
      <TabPanel tab="git" selected={tab} page={page} className={`p-5 phone:p-4 ${SCROLL_AREA}`}>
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
            changeCount={shownChangeCount(job)}
            active={open && tab === 'git'}
            onReview={onReview}
            onWatchPr={onWatchPr}
            onOpenFile={onOpenFile}
            onShowFiles={() => {
              onSelect('files');
              // The button goes with the Git tab, so focus moves to the Files tab.
              document.getElementById('workspace-tab-files')?.focus();
            }}
          />
        )}
      </TabPanel>
      <TabPanel tab="terminal" selected={tab} page={page} className="p-3">
        {terminalInitialized ? (
          isArchived ? (
            <p className="p-4 text-sm text-secondary">{t('sessionArchive.terminal')}</p>
          ) : (
            <TerminalWorkspace
              jobId={job.id}
              active={open && tab === 'terminal'}
              ready={terminalWorkspaceReady}
              signIn={chatSignIn(config, job.modelConnectionId, job.runtime)}
              signInRequest={signInRequest}
              onSignInRequestHandled={onSignInRequestHandled}
              onSignedIn={onSignedIn}
            />
          )
        ) : null}
      </TabPanel>
      <TabPanel tab="files" selected={tab} page={page} className="overflow-hidden">
        {filesInitialized ? (
          <WorkspaceFiles
            job={job}
            active={open && tab === 'files'}
            requestedPath={requestedPath}
            requestToken={requestToken}
            vscode={config?.vscode_enabled && !isArchived}
          />
        ) : null}
      </TabPanel>
      {chats.map((chat) => (
        <TabPanel
          key={chat.id}
          tab={chat.id}
          selected={tab}
          page={page}
          data-side-chat-id={chat.id}
        >
          <SideChat
            tab={chat}
            sourceJob={job}
            sourceJobs={threadJobs}
            userId={userId}
            presentation={presentation}
            config={config}
            active={open && tab === chat.id}
          />
        </TabPanel>
      ))}
    </>
  );
}

const WorkspacePanels = memo(WorkspacePanelsView);

// Full screen and a sheet are above the page's header, sidebar and conversation; below its dialogs,
// menus and notices, which may open from inside. A sheet takes the default width: the dragged one
// is sized against the conversation.
const FULL_SCREEN =
  'fixed inset-x-0 bottom-view-b top-view-t z-40 pb-safe-b pl-safe-l pr-safe-r pt-safe-t';
const WORKSPACE_PLACE =
  'h-full lg:w-[var(--job-workspace-width)] lg:shrink-0 max-lg:fixed max-lg:bottom-view-b max-lg:right-0 max-lg:top-view-t max-lg:h-auto max-lg:pb-safe-b max-lg:pr-safe-r max-lg:pt-safe-t max-lg:z-40 max-lg:w-[min(35rem,calc(100vw-3rem))] max-lg:border-l max-lg:border-border max-lg:shadow-2xl max-sm:w-full';

/**
 * The workspace's region: a resizable column beside the conversation, a sheet over the page on a
 * narrow screen, a page on a phone, or the whole window.
 */
function WorkspacePane({
  open,
  fullScreen,
  narrow,
  page,
  width,
  onExitFullScreen,
  onClose,
  children,
}: {
  open: boolean;
  /** Not on a phone, whose page is all there is. */
  fullScreen: boolean;
  narrow: boolean;
  page: boolean;
  width: number;
  onExitFullScreen: () => void;
  /** Close the pane beside the conversation, giving focus back to what opened it. */
  onClose: () => void;
  children: ReactNode;
}) {
  const t = useT();
  const pane = useRef<HTMLElement>(null);
  const over = narrow && open;
  const sheet = over && !page;
  useSheet(pane, sheet);
  usePartPage(pane, over && page);
  // One layer at a time: full screen, then the pane. A field, a dialog, a menu and a terminal have
  // their own use for the key.
  useEscape(open, 'pane', ({ target }) => {
    const from = target instanceof Element ? target : null;
    if (!over && !pane.current?.contains(from)) return false;
    if (from?.closest(`${KEYBOARD_INPUT_SELECTOR}, ${OTHER_DIALOG}, [role="menu"], .xterm`))
      return false;
    return fullScreen ? onExitFullScreen() : onClose();
  });
  return (
    <>
      {sheet && !fullScreen ? <SheetScrim onClose={onClose} /> : null}
      <aside
        ref={pane}
        id="job-workspace-pane"
        data-side-pane="workspace"
        {...sheetRole(sheet)}
        aria-label={t('workspace.region')}
        hidden={!open}
        data-full-screen={fullScreen || undefined}
        data-page={page ? '' : undefined}
        // In full screen or a sheet a click on text keeps focus in the pane, where its Escape is
        // handled.
        tabIndex={fullScreen || over ? -1 : undefined}
        style={{ '--job-workspace-width': `${width}px` } as CSSProperties}
        // `PaneMotion` draws it opening and closing.
        className={`${open ? 'flex' : 'hidden'} min-h-0 min-w-0 flex-col overflow-hidden bg-surface outline-none ${
          page ? `${PART_PAGE} pb-safe-b` : fullScreen ? FULL_SCREEN : WORKSPACE_PLACE
        }`}
      >
        {children}
      </aside>
    </>
  );
}

const INSPECTOR_PLACE =
  'h-full border-l border-border bg-surface lg:w-[var(--job-inspector-width)] lg:shrink-0 max-lg:fixed max-lg:bottom-view-b max-lg:right-0 max-lg:top-view-t max-lg:h-auto max-lg:pb-safe-b max-lg:pr-safe-r max-lg:pt-safe-t max-lg:z-40 max-lg:w-[min(25rem,calc(100vw-3rem))] max-lg:shadow-2xl';

function InspectorPane({
  open,
  narrow,
  phone,
  label,
  width,
  onClose,
  children,
}: {
  open: boolean;
  narrow: boolean;
  phone: boolean;
  label: string;
  width: number;
  onClose: () => void;
  children: ReactNode;
}) {
  const pane = useRef<HTMLElement>(null);
  const sheet = narrow && open;
  // Escape around the open inspector is useJobDetailPanels' to handle.
  useSheet(pane, sheet);
  return (
    <>
      {sheet ? <SheetScrim onClose={onClose} /> : null}
      <aside
        ref={pane}
        id="job-inspector-pane"
        data-side-pane="inspector"
        {...sheetRole(sheet)}
        aria-label={label}
        hidden={!open}
        tabIndex={sheet ? -1 : undefined}
        data-foot={phone ? '' : undefined}
        style={
          // One height for all steps: the reader goes from one to the next.
          (phone
            ? { height: FOOT_SHEET_ROOM }
            : { '--job-inspector-width': `${width}px` }) as CSSProperties
        }
        className={`${open ? 'flex' : 'hidden'} min-h-0 min-w-0 flex-col overflow-hidden outline-none ${phone ? FOOT_SHEET : INSPECTOR_PLACE}`}
      >
        {children}
      </aside>
    </>
  );
}

export function JobDetailSidePanels({
  panels,
  job,
  userId,
  presentation,
  config,
  events,
  eventsLoading,
  eventsFailed,
  threadJobs,
  lineage = null,
  terminalWorkspaceReady,
  onReview,
  onWatchPr,
  onSignedIn,
}: {
  panels: JobDetailPanels;
  job: AgentJob;
  userId?: string;
  /** The level of Chat, for the side chats too. */
  presentation?: TranscriptPresentation;
  config: AgentConfigApi | null;
  events: StoredEvent[];
  /** The page is still reading the events, or could not read them all. */
  eventsLoading: boolean;
  eventsFailed: boolean;
  threadJobs: AgentJobApi[];
  /** Where a fork came from: its inherited steps can be inspected too. */
  lineage?: ForkLineage | null;
  terminalWorkspaceReady: boolean;
  onReview?: () => void;
  onWatchPr?: () => void;
  onSignedIn?: () => void;
}) {
  const t = useT();
  const {
    workspaceOpen,
    workspaceFullScreen,
    toggleWorkspaceFullScreen,
    workspacePane,
    workspaceInitialized,
    workspaceTab,
    workspaceTabs,
    openWorkspace,
    openWorkspaceFile,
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
    stepFilter,
    setStepFilter,
    selectInspectorTab,
    selectStep,
    closeInspector,
  } = panels;
  const inspectorSteps = useInspectorSteps(trajectorySteps, lineage);
  const workspaceJob = useWorkspaceJob(job);
  const narrow = useNarrowLayout();
  const phone = usePhone();
  // The page's actions are new on every render; the retained panels hold these, which keep one
  // identity.
  const actions = useRef({ onReview, onWatchPr, onSignedIn });
  actions.current = { onReview, onWatchPr, onSignedIn };
  const review = useCallback(() => actions.current.onReview?.(), []);
  const watchPr = useCallback(() => actions.current.onWatchPr?.(), []);
  const signedIn = useCallback(() => actions.current.onSignedIn?.(), []);
  const closeRecordedFile = useCallback(() => setRecordedFile(null), [setRecordedFile]);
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
      {/* In full screen the pane keeps its place in the row, so the
          conversation behind it is not laid out again on the way in and out. */}
      {workspaceFullScreen ? (
        <div
          aria-hidden="true"
          style={{ width: workspacePane.width + PANE_SEAM_PX }}
          className="hidden shrink-0 bg-surface lg:block"
        />
      ) : null}

      <WorkspacePane
        open={workspaceOpen}
        fullScreen={workspaceFullScreen && !phone}
        narrow={narrow}
        page={phone}
        width={workspacePane.width}
        onExitFullScreen={toggleWorkspaceFullScreen}
        onClose={toggleWorkspace}
      >
        {workspaceInitialized ? (
          <WorkspacePanels
            job={workspaceJob}
            userId={userId}
            presentation={presentation}
            config={config}
            threadJobs={threadJobs}
            open={workspaceOpen}
            page={phone}
            fullScreen={workspaceFullScreen}
            tab={workspaceTab}
            chats={workspaceTabs.chats}
            gitInitialized={gitInitialized}
            terminalInitialized={terminalInitialized}
            filesInitialized={filesInitialized}
            requestedPath={requestedFile?.path}
            requestToken={requestedFile?.token}
            recordedFile={recordedFile}
            terminalWorkspaceReady={terminalWorkspaceReady}
            signInRequest={signInRequest}
            onSignInRequestHandled={signInRequestHandled}
            onSignedIn={signedIn}
            onSelect={openWorkspace}
            onOpenFile={openWorkspaceFile}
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

      <InspectorPane
        open={inspector !== null}
        narrow={narrow}
        phone={phone}
        label={t(inspector?.kind === 'run' ? 'stepDetails.runDetails' : 'stepDetails.title')}
        width={inspectorPane.width}
        onClose={closeInspector}
      >
        {inspector ? (
          <TrajectoryInspector
            selection={inspector}
            steps={inspectorSteps}
            {...{ events, eventsLoading, eventsFailed }}
            jobs={threadJobs}
            currentJob={job}
            query={trajectoryQuery}
            onClearQuery={() => setTrajectoryQuery('')}
            filter={stepFilter}
            onClearFilter={() => setStepFilter(null)}
            onSelectTab={selectInspectorTab}
            onSelectStep={selectStep}
            onClose={closeInspector}
            onOpenGitDiff={() => openWorkspace('git')}
          />
        ) : null}
      </InspectorPane>
    </>
  );
}
