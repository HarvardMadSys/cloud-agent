'use client';

import {
  startTransition,
  useCallback,
  useEffect,
  useReducer,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { useRouter } from 'next/navigation';
import type { AgentConfigApi, AgentJobApi, AgentPluginInputApi } from '@/lib/api/agents';
import { announceAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { useFirstRun } from './firstRun';
import { FirstVisitGuide, useFirstVisit } from './FirstVisitGuide';
import { forgetComposerDraft, peekComposerDraft } from '../githubReturn';
import { settleTaskOpening, taskOpeningSeq } from '../taskOpening';
import { useOfferedEffort } from '@/components/features/agents/models/effort';
import { useAuth, useT } from '@/components/providers';
import { useComposerDraftStore } from './useComposerDraft';
import { Picker } from './Picker';
import { DeferredPromptRewrite } from './DeferredPromptRewrite';
import { ComposerFrame } from './composerFrame';
import { RepositoryPicker } from './RepositoryPicker';
import { RunButton } from './RunButton';
import { TaskRunSettings } from './RunSettings';
import {
  ComposerOptionsButton,
  ComposerOptionsPanel,
  useComposerOptions,
} from '../job-detail/ComposerOptions';
import { DeferredCreateRepositoryDialog } from './DeferredCreateRepositoryDialog';
import { ComposerPlusMenu } from './ComposerPlusMenu';
import { useContextCommandDialog } from '../context/ContextCommandDialog';
import { useAttachments } from '../attachments/useAttachments';
import { useFileDrop } from '../attachments/useFileDrop';
import { takesGoals } from '../goal/takesGoals';
import { useGoalCommand } from '../goal/useGoalCommand';
import { mcpBlockedReason, useComposerMcp } from '../mcp/useComposerMcp';
import { useComposerSsh } from '../ssh/useComposerSsh';
import { NEW_TASK_DRAFT, readNewTaskDraft } from './newTaskDraft';
import { pluginGate } from './pluginGate';
import { branchListNote, ownBranch, useBranchChoice, useBranchList } from './useBranchChoice';
import { useRepositoryChoice } from './useRepositoryChoice';
import { useRepositoryRequest } from './useRepositoryRequest';
import { NewTaskContextBar, useEnvironmentSummary } from './NewTaskContextBar';
import { NewTaskDialogs } from './NewTaskDialogs';
import { NewTaskFrame, NewTaskHeading } from './NewTaskHeading';
import { NewTaskNotices } from './NewTaskNotices';
import { NewTaskPrompt } from './NewTaskPrompt';
import { NewTaskStatus, useKeyboardHintId } from './NewTaskStatus';
import { NimboOnBox } from './nimbo/NimboOnBox';
import { DeferredSourceControlNotice } from './DeferredSourceControlNotice';
import { selectableRepos, sourceControlState } from './repositoryChoice';
import { runReadiness } from './runReadiness';
import { useRoomUnderBox } from './roomUnderBox';
import { ComposerModeNotices, useModelNotice } from './SubscriptionMode';
import { DeferredPreTaskSignIn } from '../workspace/DeferredPreTaskSignIn';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';
import { taskBoxClass, TaskControlsOutline } from './taskBox';
import { TaskRow } from './TaskRow';
import { useFocusOnArrival } from './useFocusOnArrival';
import { useGitHubTrip } from './useGitHubTrip';
import { useNewTaskConfig } from './useNewTaskConfig';
import { useNewTaskSend } from './useNewTaskSend';
import { useOpenPopup } from './useOpenPopup';
import { useSkillChoice } from './useSkillChoice';
import { useSentText } from './useSentText';
import { useTypedTask } from './useTypedTask';
import { useComposerMode } from './useComposerMode';
import { useComposerModel } from './useComposerModel';
import { useEnvironmentStatus } from './useEnvironmentStatus';
import { EnvironmentPicker } from '../environment/EnvironmentPicker';
import type { EnvironmentSelection } from '../environment/useEnvironmentChoice';
import { useStartModel } from './useStartModel';
import { UserAvatar } from './UserAvatar';
import { DeferredHomeInsights } from './DeferredHomeInsights';
import { useUserHomeProfile } from './useUserHomeProfile';
import { useAutoGrow } from './useAutoGrow';
import { useStarterInsert } from './suggestionStarter';
import type { NamedProjectApi } from '@/lib/api/projects';
import { namedProjectId, namedProjectKey, TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { useAction } from '@/lib/useAction';
import { useWasDrawn } from '../opening';
import {
  DeferredProjectDialog,
  DeferredProjectEnvironment,
} from '../projects/DeferredProjectDialog';
import { useNamedProjects } from '../projects/useNamedProjects';

function createProjectHandler(
  userId: string | undefined,
  submitting: boolean,
  openDialog: () => void,
): (() => void) | undefined {
  if (!userId) return undefined;
  return () => {
    if (!submitting) openDialog();
  };
}

function runButtonMissing(
  missingRepository: boolean,
  missingModel: boolean,
): 'repository' | 'model' | null {
  if (missingRepository) return 'repository';
  if (missingModel) return 'model';
  return null;
}

function ComposerEnvironmentSlot({
  repo,
  temporary,
  selectedProjectId,
  namedProjects,
  availableRepos,
  open,
  reread,
  onOpen,
  onClose,
  onChange,
  onStatusChange,
  onSummaryChange,
}: {
  repo: string;
  temporary: boolean;
  selectedProjectId: string | null;
  namedProjects: readonly NamedProjectApi[];
  availableRepos: string[];
  open: boolean;
  reread: number;
  onOpen: () => void;
  onClose: () => void;
  onChange: (selection: EnvironmentSelection | null) => void;
  onStatusChange: (status: ReturnType<typeof useEnvironmentStatus>[0]) => void;
  onSummaryChange: ReturnType<typeof useEnvironmentSummary>['onChange'];
}) {
  if (selectedProjectId) {
    const selectedProject = namedProjects.find((item) => item.id === selectedProjectId) ?? null;
    return (
      <DeferredProjectEnvironment
        key={repo}
        projectId={selectedProjectId}
        project={selectedProject}
        availableRepos={availableRepos}
        open={open}
        onClose={onClose}
        onChange={onChange}
        onStatusChange={onStatusChange}
        onSummaryChange={onSummaryChange}
      />
    );
  }
  return (
    <EnvironmentPicker
      key={repo}
      repo={temporary ? '' : repo}
      temporary={temporary}
      open={open}
      reread={reread}
      onOpen={onOpen}
      onClose={onClose}
      onChange={onChange}
      onStatusChange={onStatusChange}
      onSummaryChange={onSummaryChange}
    />
  );
}

function ComposerBranchPicker({
  temporary,
  selectedProjectId,
  repo,
  branchChoice,
}: {
  temporary: boolean;
  selectedProjectId: string | null;
  repo: string;
  branchChoice: ReturnType<typeof useBranchChoice>;
}) {
  const t = useT();
  if (temporary || selectedProjectId) return null;
  return (
    <Picker
      toolbar
      label={t('composer.branch')}
      value={branchChoice.branch}
      options={branchChoice.branches}
      onChange={(next) => branchChoice.pickBranch(repo, next)}
      note={branchListNote(branchChoice.truncated, t)}
    />
  );
}

function ComposerProjectDialog({
  open,
  availableRepos,
  existingProjectNames,
  onClose,
  onSelectSingleRepo,
  onSaved,
}: {
  open: boolean;
  availableRepos: string[];
  existingProjectNames: string[];
  onClose: () => void;
  onSelectSingleRepo: (repo: string) => void;
  onSaved: (projectKey: string) => void;
}) {
  if (!open) return null;
  return (
    <DeferredProjectDialog
      availableRepos={availableRepos}
      existingProjectNames={existingProjectNames}
      onClose={onClose}
      onSelectSingleRepo={onSelectSingleRepo}
      onSaved={(saved) => onSaved(namedProjectKey(saved.id))}
    />
  );
}

export function TaskComposer({ initialRepo }: { initialRepo?: string }) {
  const { state } = useAuth();
  const userId = state.user?.id;
  const router = useRouter();
  const [created, setCreated] = useState<AgentJobApi | null>(null);
  // In one transition, so this New task is drawn until the router has moved. A click on New task
  // ends the move here instead, and then a new one takes its place: its text has been sent.
  const moveTo = (task: AgentJobApi) =>
    startTransition(() => {
      router.push(`/${task.id}`);
      setCreated(task);
    });
  // Only then: the sidebar reads its list again by itself when the address changes.
  useEffect(() => {
    if (!created) return;
    settleTaskOpening(taskOpeningSeq());
    announceAgentSessionsChanged({ threadIds: [created.thread_id] });
  }, [created]);
  return (
    <TaskComposerContent
      key={`${userId ?? 'anonymous'}:${created?.id ?? ''}`}
      userId={userId}
      initialRepo={initialRepo}
      moveTo={moveTo}
    />
  );
}

function TaskComposerContent({
  initialRepo,
  userId,
  moveTo,
}: {
  initialRepo?: string;
  userId?: string;
  /** Moves to the page of the task created here. */
  moveTo: (task: AgentJobApi) => void;
}) {
  const t = useT();
  const userProfile = useUserHomeProfile(userId);
  // A create made before New task was opened again can land while it shows that task's text, which
  // Run would then create a second time.
  // Only written here: the box shows `task`, and reading the store too would draw every keystroke
  // twice.
  const draftStore = useComposerDraftStore({
    userId,
    threadId: 'new-task',
    onSentElsewhere: () => setTask(''),
    place: NEW_TASK_DRAFT,
  });
  // The draft noted before a trip to GitHub fills in when none was saved here.
  const [draft] = useState(() => {
    const saved = readNewTaskDraft(draftStore.capture().value);
    const returning = peekComposerDraft(userId);
    return saved ?? (returning ? { ...returning, effort: '', branch: '', plugins: [] } : null);
  });
  const [task, setTask] = useState(() => draft?.task ?? '');
  const skills = useSkillChoice(userId);
  const { chosenSkills, selectedSkills } = skills;
  const [plugins, setPlugins] = useState<AgentPluginInputApi[]>(() => draft?.plugins ?? []);
  const [goalHint, setGoalHint] = useState<string | null>(null);
  const popup = useOpenPopup();
  const { open: openPopup } = popup;
  const contextCommand = useContextCommandDialog(() => taskBox.current?.focus());
  const taskBox = useRef<HTMLTextAreaElement>(null);
  const composerFrame = useRef<HTMLDivElement>(null);
  useAutoGrow(taskBox, task, 3);
  useTypedTask(taskBox, userId, task, setTask);
  const still = useWasDrawn();
  const insertSuggestion = useStarterInsert(taskBox, setTask);
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  // The config is the account's last answer, and the read that confirms it is on its way.
  const [provisional, setProvisional] = useState(false);
  const repository = useRepositoryChoice(draft, config, provisional, initialRepo);
  const { repo, setRepo, settleRepo } = repository;
  const temporary = repo === TEMPORARY_WORKSPACE;
  const selectedProjectId = namedProjectId(repo);
  const { namedProjects } = useNamedProjects(userId, config);
  // Loading until the picker reports for this repository, not the last one.
  const [environmentStatus, setEnvironmentStatus] = useEnvironmentStatus(repo);
  const [environmentSelection, setEnvironmentSelection] = useState<EnvironmentSelection | null>(
    null,
  );
  const [environmentReread, rereadEnvironments] = useReducer((count: number) => count + 1, 0);
  const environmentSummary = useEnvironmentSummary();
  // A repository the opening link asked for that this account cannot use.
  const [unavailableRepo, setUnavailableRepo] = useState<string | null>(null);
  const { busy: refreshing, run: runRefresh } = useAction();
  const keyboardHintId = useKeyboardHintId();
  const { configRead } = useFirstRun();
  const branchChoice = useBranchChoice(draft);
  const { branch, branchOptionsRepo } = branchChoice;
  const startModel = useStartModel();
  const modes = useComposerMode(config, draft, startModel.start, userId);
  const { mode, runtime, setRuntime } = modes;
  const openPlanSignIn = useCallback(
    (target: PreTaskSignInTarget) => openPopup({ name: 'signIn', target }),
    [openPopup],
  );
  const composerModel = useComposerModel(
    draft,
    runtime,
    mode,
    modes.switchMode,
    startModel,
    openPlanSignIn,
    modes.subscriptions,
  );
  const { draftFields, requestFields, missingModel } = composerModel;
  const { model, connectionId } = composerModel.choice;
  const [effort, setEffort] = useState(draft?.effort ?? '');
  const [rewriting, setRewriting] = useState(false);
  const options = useComposerOptions(rewriting);
  const attachments = useAttachments(t, config?.attachment_limits);
  const mcp = useComposerMcp(t, userId);
  const ssh = useComposerSsh();
  const savedBranch = ownBranch(branchChoice.picked.current, draft, repo);
  const draftFor = (where: string, text: string) =>
    JSON.stringify({
      task: text,
      repo: where,
      repoLost: (!where && repository.asked) || undefined,
      ...modes.draftFields,
      runtime,
      ...draftFields,
      effort,
      branch: savedBranch,
      plugins,
    });
  const { unsent, send: sendText } = useSentText(draftStore, task, (text) =>
    draftFor(repository.held, text),
  );

  useRepositoryRequest({
    initialRepo,
    config,
    provisional,
    chosen: repository.chosen,
    asked: repository.asked,
    draft,
    setRuntime,
    setRepo: repository.applyRepo,
    setUnavailableRepo,
    askForRepository: popup.askForRepository,
  });

  useEffect(() => {
    if (draft) forgetComposerDraft(userId);
  }, [draft, userId]);

  const { applyConfig, locked, loading, loadError, configRefreshing, refreshConfig } =
    useNewTaskConfig({
      config,
      setConfig,
      setProvisional,
      taskBox,
      adoptModels: composerModel.adoptModels,
      configRead,
      settleRepo,
      setRuntime,
      userId,
    });

  // A switch to a pair without the chosen level puts it back on Auto.
  const effortChoice = useOfferedEffort(
    config,
    runtime,
    model,
    connectionId,
    effort,
    setEffort,
    provisional,
  );

  useBranchList(branchChoice, repo, temporary, config, draft);

  const { pluginsSupported, pluginBlockedReason, pluginsBlocked } = pluginGate(
    config,
    runtime,
    plugins,
    t,
  );

  const send = useNewTaskSend({
    userId,
    task,
    sendText,
    attachments,
    choices: {
      temporary,
      repo,
      chosenSkills,
      mcp,
      ssh,
      plugins,
      runtime,
      requestFields,
      environmentSelection,
      effort,
    },
    branch,
    branchOptionsRepo,
    savedBranch,
    pluginsBlocked,
    pluginBlockedReason,
    setGoalHint,
    rereadEnvironments,
    moveTo,
    t,
  });
  const { submitting } = send;
  const goalCommand = useGoalCommand({
    value: task,
    setValue: setTask,
    focusComposer: () => taskBox.current?.focus(),
    setHint: setGoalHint,
    onApply: send.applyGoalObjective,
    onError: send.fail,
    goals: takesGoals(config, runtime),
    onContext: contextCommand.open,
  });

  const { needs, note } = sourceControlState(config);
  const disconnected = config?.github_connected === false;
  const canConnect = Boolean(config?.github_install_url) && !locked;
  const { busy, missingRepository, canRun } = runReadiness({
    config,
    repo,
    configRefreshing,
    task,
    starting: submitting || goalCommand.busy,
    environmentStatus,
    environmentSelection,
    uploading: attachments.uploading,
    pluginsBlocked,
    runtime,
    model,
  });
  useFocusOnArrival(taskBox, locked);
  const drop = useFileDrop({
    disabled: locked || busy,
    onDrop: (files) => void attachments.addDropped(files, send.fail),
  });

  const { leaving, goToGitHub } = useGitHubTrip({
    initialRepo,
    userId,
    temporary,
    returnDraft: { task: unsent, repo: temporary ? '' : repo, runtime, ...draftFields },
    saveDraft: draftStore.setValue,
    repositoryDraft: () => draftFor('', unsent),
    setError: send.fail,
    t,
  });

  function chooseRepository(next: string) {
    repository.pickRepo(next);
    setUnavailableRepo(null);
  }

  /**
   * Read the repository list again, for a repository just given to the App. A list that GitHub has
   * yet to complete is asked for as it is: `fresh` would begin it again.
   */
  async function refreshRepositories() {
    const cfg = await refreshConfig(note ? { retry: true } : { fresh: true });
    if (cfg && unavailableRepo && cfg.repos.includes(unavailableRepo)) {
      setRepo(unavailableRepo);
      setUnavailableRepo(null);
    }
  }

  async function run() {
    if (!canRun) {
      if (missingRepository && task.trim() && !busy) {
        popup.open({ name: 'repository', fromTask: true });
      } else if (missingModel && !busy) popup.open('settings');
      return;
    }
    if (await goalCommand.submit()) return;
    await send.sendTask();
  }

  const modelNotice = useModelNotice(config, modes);
  const { firstVisit, hushed } = useFirstVisit({ loading, needs, modelNotice });
  const room = useRoomUnderBox();
  const projectControls = (
    <>
      <RepositoryPicker
        repos={selectableRepos(config)}
        namedProjects={namedProjects}
        note={note}
        value={repo}
        onChange={chooseRepository}
        open={popup.isOpen('repository')}
        onOpenChange={(next) => {
          if (next) popup.open({ name: 'repository', fromTask: false });
          else popup.close('repository');
        }}
        onRefresh={() => void runRefresh(refreshRepositories)}
        onConfigure={config?.github_install_url ? () => void goToGitHub('manage') : undefined}
        onCreate={() => {
          if (!submitting) popup.open('createRepository');
        }}
        onCreateProject={createProjectHandler(userId, submitting, () =>
          popup.open('createProject'),
        )}
        disconnected={disconnected}
        onConnect={canConnect ? () => void goToGitHub('connect') : undefined}
        refreshing={refreshing}
        createDisabled={submitting}
        returnFocusTo={popup.repositoryFromTask ? taskBox : undefined}
      />
      <ComposerBranchPicker
        temporary={temporary}
        selectedProjectId={selectedProjectId}
        repo={repo}
        branchChoice={branchChoice}
      />
    </>
  );

  return (
    <NewTaskFrame room={room}>
      <NewTaskHeading
        avatar={
          <UserAvatar view={userProfile.view} failed={userProfile.error} firstVisit={firstVisit} />
        }
        temporary={temporary}
        firstVisit={firstVisit}
        still={still}
      />

      <ComposerModeNotices config={config} modes={modes} />

      <DeferredSourceControlNotice
        needs={needs}
        leaving={leaving}
        submitting={submitting}
        goToGitHub={goToGitHub}
        onCreateRepository={() => popup.open('createRepository')}
        taskBox={taskBox}
        onRetry={() => void runRefresh(refreshRepositories)}
        retrying={refreshing}
      />

      <div
        ref={composerFrame}
        aria-disabled={locked || undefined}
        {...drop.handlers}
        style={{ '--ui-welcome-order': 1 } as CSSProperties}
        className={`${taskBoxClass(still)} ${drop.className} ${needs ? 'mt-3' : 'mt-8'} ${locked ? 'bg-surface-muted' : ''}`}
      >
        {/* Before the prompt, where the caret starts: Tab goes on to the task's own controls. */}
        <NimboOnBox
          account={userId}
          locked={locked}
          noRepositories={Boolean(needs)}
          config={config}
          modes={modes}
          taskBox={taskBox}
          cheering={submitting}
          reasoning={{ effort, offer: effortChoice.offer }}
          hushed={hushed}
        />
        <ComposerFrame.Provider value={composerFrame}>
          <NewTaskPrompt
            taskBox={taskBox}
            task={task}
            onTaskChange={(next) => {
              setTask(next);
              if (goalHint) setGoalHint(null);
            }}
            goalCommand={goalCommand}
            attachments={attachments}
            submitting={submitting}
            locked={locked}
            busy={busy}
            describedBy={modes.describedBy(keyboardHintId)}
            onRun={() => void run()}
          />

          {loading ? (
            <div className="p-2">
              <TaskControlsOutline />
            </div>
          ) : (
            <>
              <NewTaskContextBar
                task={task}
                environment={environmentSummary}
                onOpenEnvironment={() => popup.open('environment')}
                skills={selectedSkills}
                skillsChosen={chosenSkills !== null}
                onOpenSkills={() => popup.open('skills')}
                mcp={mcp}
                ssh={ssh}
                plugins={plugins.length}
                onOpenPlugins={() => popup.open('plugins')}
                disabled={busy}
                returnFocus={taskBox}
              />
              <ComposerEnvironmentSlot
                repo={repo}
                temporary={temporary}
                selectedProjectId={selectedProjectId}
                namedProjects={namedProjects}
                availableRepos={selectableRepos(config)}
                open={popup.isOpen('environment')}
                reread={environmentReread}
                onOpen={() => popup.open('environment')}
                onClose={() => popup.close('environment')}
                onChange={setEnvironmentSelection}
                onStatusChange={setEnvironmentStatus}
                onSummaryChange={environmentSummary.onChange}
              />
              <div className="p-2">
                <div className="flex min-w-0 items-center gap-0.5">
                  <ComposerPlusMenu
                    toolbar
                    tooltipSide="below"
                    disabled={busy}
                    onOpen={goalCommand.dismiss}
                    onFiles={attachments.add}
                    onOpenSkills={() => popup.open('skills')}
                    skillSummary={
                      skills.pendingSkillDefaults
                        ? t('attach.skillsDefaults')
                        : String(selectedSkills.length)
                    }
                    goalSummary={t('commands.goalHint')}
                    onOpenGoal={goalCommand.insert}
                    mcp={mcp}
                    mcpBlockedReason={runtime ? mcpBlockedReason(config, runtime, t) : undefined}
                    ssh={ssh}
                    onOpenPlugins={
                      pluginsSupported || plugins.length ? () => popup.open('plugins') : undefined
                    }
                    pluginSummary={String(plugins.length)}
                    onOpenEnvironment={repo ? () => popup.open('environment') : undefined}
                    environmentSummary={environmentSummary.name}
                  />
                  <ComposerOptionsButton toolbar options={options} tooltipSide="below" />
                  <ComposerOptionsPanel options={options}>
                    <DeferredPromptRewrite
                      open={options.open}
                      {...composerModel.rewrite}
                      value={task}
                      disabled={locked || submitting}
                      onApply={setTask}
                      onActiveChange={setRewriting}
                      focusDraft={() => taskBox.current?.focus()}
                    />
                  </ComposerOptionsPanel>
                  <div className="ui-task-model flex min-w-0 flex-1 items-center justify-end">
                    <TaskRunSettings
                      open={popup.isOpen('settings')}
                      onOpenChange={(next) =>
                        next ? popup.open('settings') : popup.close('settings')
                      }
                      config={config}
                      modes={modes}
                      model={composerModel}
                      effort={{ value: effort, choice: effortChoice, connectionId }}
                    />
                  </div>
                  <RunButton
                    disabled={!canRun}
                    starting={submitting || goalCommand.busy}
                    missing={runButtonMissing(missingRepository, missingModel)}
                    onRun={() => void run()}
                  />
                </div>
              </div>
            </>
          )}
        </ComposerFrame.Provider>
      </div>

      <TaskRow
        loading={loading}
        project={projectControls}
        config={config}
        modes={modes}
        model={composerModel}
        onSignIn={openPlanSignIn}
        onOpenModels={() => popup.open('settings')}
      />

      <NewTaskStatus
        pluginsBlocked={pluginsBlocked}
        pluginBlockedReason={pluginBlockedReason}
        onManagePlugins={() => popup.open('plugins')}
        leaving={leaving === 'connect'}
        keyboardHintId={keyboardHintId}
      />

      {firstVisit ? (
        <FirstVisitGuide
          config={config}
          needs={needs}
          locked={locked}
          modelNotice={modelNotice}
          repo={repo}
          chooseRepository={chooseRepository}
          askForRepository={popup.askForRepository}
          task={task}
          onUse={insertSuggestion}
        />
      ) : userId ? (
        <DeferredHomeInsights
          view={userProfile.view}
          loading={userProfile.loading}
          error={userProfile.error}
          onRetry={userProfile.retry}
          onUse={insertSuggestion}
          disabled={locked}
          // From the first paint, so that the centred column does not move as they come.
          reserve
        />
      ) : null}
      {contextCommand.dialog}
      <DeferredPreTaskSignIn
        offered={Boolean(composerModel.picker.groupActions)}
        target={popup.signInTarget}
        onClose={() => popup.close('signIn')}
      />
      <NewTaskDialogs
        popup={popup}
        runtime={runtime}
        plugins={plugins}
        setPlugins={setPlugins}
        pluginBlockedReason={pluginBlockedReason}
        config={config}
        selectedSkills={skills.knownSkills}
        setChosenSkills={skills.setChosenSkills}
      />
      <ComposerProjectDialog
        open={popup.isOpen('createProject')}
        availableRepos={selectableRepos(config)}
        existingProjectNames={namedProjects.map((item) => item.name)}
        onClose={() => popup.close('createProject')}
        onSelectSingleRepo={(singleRepo) => {
          chooseRepository(singleRepo);
          taskBox.current?.focus();
        }}
        onSaved={(projectKey) => {
          chooseRepository(projectKey);
          taskBox.current?.focus();
        }}
      />
      <DeferredCreateRepositoryDialog
        open={popup.isOpen('createRepository')}
        onClose={() => popup.close('createRepository')}
        onAvailable={(repo, config) => {
          applyConfig(config);
          chooseRepository(repo);
          taskBox.current?.focus();
        }}
      />

      <NewTaskNotices
        skillLibrary={skills.skillLibrary}
        goalHint={goalHint}
        unavailableHint={composerModel.unavailableHint}
        unavailableRepo={unavailableRepo}
        disconnected={disconnected}
        loadError={loadError}
        error={send.error}
        config={config}
        refreshing={refreshing}
        refreshRepositories={refreshRepositories}
      />
    </NewTaskFrame>
  );
}
