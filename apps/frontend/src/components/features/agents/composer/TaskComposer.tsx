'use client';

import {
  useCallback,
  useEffect,
  useId,
  useReducer,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import type { AgentConfigApi, AgentPluginInputApi } from '@/lib/api/agents';
import { isFirstVisit, useFirstRun } from '../firstRun';
import { GettingStartedChecklist } from './GettingStartedChecklist';
import { forgetComposerDraft, peekComposerDraft } from '../githubReturn';
import { useOfferedEffort } from './effort';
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
import { readNewTaskDraft } from './newTaskDraft';
import { pluginGate } from './pluginGate';
import { branchListNote, ownBranch, useBranchChoice, useBranchList } from './useBranchChoice';
import { useRepositoryChoice } from './useRepositoryChoice';
import { useRepositoryRequest } from './useRepositoryRequest';
import { FirstVisitSteps } from './FirstVisitSteps';
import { NewTaskContextBar, useEnvironmentSummary } from './NewTaskContextBar';
import { NewTaskDialogs } from './NewTaskDialogs';
import { NewTaskFrame, NewTaskHeading } from './NewTaskHeading';
import { NewTaskNotices } from './NewTaskNotices';
import { NewTaskPrompt } from './NewTaskPrompt';
import { NewTaskStatus } from './NewTaskStatus';
import { NimboOnBox } from './nimbo/NimboOnBox';
import { DeferredSourceControlNotice } from './DeferredSourceControlNotice';
import { selectableRepos, sourceControlState } from './repositoryChoice';
import { runReadiness } from './runReadiness';
import { useRoomUnderBox } from './roomUnderBox';
import { ComposerModeNotices } from './SubscriptionMode';
import { DeferredPreTaskSignIn } from '../workspace/DeferredPreTaskSignIn';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';
import { taskBoxClass, TaskControlsOutline } from './taskBox';
import { TaskRow } from './TaskRow';
import { useFocusOnArrival } from './useFocusOnArrival';
import { useGitHubTrip } from './useGitHubTrip';
import { useNewTaskConfig } from './useNewTaskConfig';
import { useNewTaskSend } from './useNewTaskSend';
import { useSkillChoice } from './useSkillChoice';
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
import { useMountedRef } from '@/lib/useMountedRef';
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
  return (
    <TaskComposerContent key={userId ?? 'anonymous'} userId={userId} initialRepo={initialRepo} />
  );
}

function TaskComposerContent({ initialRepo, userId }: { initialRepo?: string; userId?: string }) {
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
  });
  const mounted = useMountedRef();
  // The draft noted before a trip to GitHub fills in when none was saved here.
  const [draft] = useState(() => {
    const saved = readNewTaskDraft(draftStore.capture().value);
    const returning = peekComposerDraft(userId);
    return saved ?? (returning ? { ...returning, effort: '', branch: '', plugins: [] } : null);
  });
  const [task, setTask] = useState(() => draft?.task ?? '');
  const skills = useSkillChoice(userId);
  const { chosenSkills, selectedSkills } = skills;
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [plugins, setPlugins] = useState<AgentPluginInputApi[]>(() => draft?.plugins ?? []);
  const [pluginsOpen, setPluginsOpen] = useState(false);
  const [goalHint, setGoalHint] = useState<string | null>(null);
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
  const [createProjectOpen, setCreateProjectOpen] = useState(false);
  // Loading until the picker reports for this repository, not the last one.
  const [environmentStatus, setEnvironmentStatus] = useEnvironmentStatus(repo);
  const [environmentSelection, setEnvironmentSelection] = useState<EnvironmentSelection | null>(
    null,
  );
  const [environmentOpen, setEnvironmentOpen] = useState(false);
  const [environmentReread, rereadEnvironments] = useReducer((count: number) => count + 1, 0);
  const environmentSummary = useEnvironmentSummary();
  const [repoPickerOpen, setRepoPickerOpen] = useState(false);
  // Enter with no repository opens the picker; the choice then hands the caret back to the task.
  const [repoPickerFromTask, setRepoPickerFromTask] = useState(false);
  // A repository the opening link asked for that this account cannot use.
  const [unavailableRepo, setUnavailableRepo] = useState<string | null>(null);
  const { busy: refreshing, run: runRefresh } = useAction();
  const [createRepositoryOpen, setCreateRepositoryOpen] = useState(false);
  const keyboardHintId = useId();
  const firstRun = useFirstRun();
  const branchChoice = useBranchChoice(draft);
  const { branch, branchOptionsRepo } = branchChoice;
  const startModel = useStartModel();
  const modes = useComposerMode(config, draft, startModel.start, userId);
  const { mode, runtime, setRuntime } = modes;
  const [signInTarget, setSignInTarget] = useState<PreTaskSignInTarget | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const openPlanSignIn = useCallback((target: PreTaskSignInTarget) => {
    setSettingsOpen(false);
    setSignInTarget(target);
  }, []);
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
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const attachments = useAttachments(t, config?.attachment_limits);
  const mcp = useComposerMcp(t, userId);
  const ssh = useComposerSsh();
  const saveDraft = draftStore.setValue;
  const savedBranch = ownBranch(branchChoice.picked.current, draft, repo);
  const draftFor = (where: string) =>
    JSON.stringify({
      task,
      repo: where,
      repoLost: (!where && repository.asked) || undefined,
      ...modes.draftFields,
      runtime,
      ...draftFields,
      effort,
      branch: savedBranch,
      plugins,
    });
  const draftValue = draftFor(repository.held);
  useEffect(() => saveDraft(draftValue), [saveDraft, draftValue]);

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
    setRepoPickerFromTask,
    setRepoPickerOpen,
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
      configRead: firstRun.configRead,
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
    draftStore,
    mounted,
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
    setSubmitting,
    setError,
    rereadEnvironments,
    t,
  });
  const goalCommand = useGoalCommand({
    value: task,
    setValue: setTask,
    focusComposer: () => taskBox.current?.focus(),
    setHint: setGoalHint,
    onApply: send.applyGoalObjective,
    onError: setError,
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
    onDrop: (files) => void attachments.addDropped(files, setError),
  });

  const { leaving, goToGitHub } = useGitHubTrip({
    initialRepo,
    userId,
    temporary,
    returnDraft: { task, repo: temporary ? '' : repo, runtime, ...draftFields },
    saveDraft,
    repositoryDraft: () => draftFor(''),
    setError,
    t,
  });

  function openRepositoryPicker(fromTask: boolean) {
    setRepoPickerFromTask(fromTask);
    setRepoPickerOpen(true);
  }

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
      if (missingRepository && task.trim() && !busy) openRepositoryPicker(true);
      else if (missingModel && !busy) setSettingsOpen(true);
      return;
    }
    if (await goalCommand.submit()) return;
    await send.sendTask();
  }

  const firstVisit = !loading && isFirstVisit(firstRun);
  // Keep room for the coming suggestions from the first paint, so the centred column does not move.
  const reserveSuggestions = !firstVisit;
  const room = useRoomUnderBox();
  const projectControls = (
    <>
      <RepositoryPicker
        repos={selectableRepos(config)}
        namedProjects={namedProjects}
        note={note}
        value={repo}
        onChange={chooseRepository}
        open={repoPickerOpen}
        onOpenChange={(next) => {
          if (next) openRepositoryPicker(false);
          else setRepoPickerOpen(false);
        }}
        onRefresh={() => void runRefresh(refreshRepositories)}
        onConfigure={config?.github_install_url ? () => void goToGitHub('manage') : undefined}
        onCreate={() => {
          if (!submitting) setCreateRepositoryOpen(true);
        }}
        onCreateProject={createProjectHandler(userId, submitting, () => setCreateProjectOpen(true))}
        disconnected={disconnected}
        onConnect={canConnect ? () => void goToGitHub('connect') : undefined}
        refreshing={refreshing}
        createDisabled={submitting}
        returnFocusTo={repoPickerFromTask ? taskBox : undefined}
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
        avatar={<UserAvatar view={userProfile.view} />}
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
        setCreateRepositoryOpen={setCreateRepositoryOpen}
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
                onOpenEnvironment={() => setEnvironmentOpen(true)}
                skills={selectedSkills}
                skillsChosen={chosenSkills !== null}
                onOpenSkills={() => setSkillsOpen(true)}
                mcp={mcp}
                ssh={ssh}
                plugins={plugins.length}
                onOpenPlugins={() => setPluginsOpen(true)}
                disabled={busy}
                returnFocus={taskBox}
              />
              <ComposerEnvironmentSlot
                repo={repo}
                temporary={temporary}
                selectedProjectId={selectedProjectId}
                namedProjects={namedProjects}
                availableRepos={selectableRepos(config)}
                open={environmentOpen}
                reread={environmentReread}
                onOpen={() => setEnvironmentOpen(true)}
                onClose={() => setEnvironmentOpen(false)}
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
                    onOpenSkills={() => setSkillsOpen(true)}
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
                      pluginsSupported || plugins.length ? () => setPluginsOpen(true) : undefined
                    }
                    pluginSummary={String(plugins.length)}
                    onOpenEnvironment={repo ? () => setEnvironmentOpen(true) : undefined}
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
                      open={settingsOpen}
                      onOpenChange={setSettingsOpen}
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
        onOpenModels={() => setSettingsOpen(true)}
      />

      <NewTaskStatus
        pluginsBlocked={pluginsBlocked}
        pluginBlockedReason={pluginBlockedReason}
        onManagePlugins={() => setPluginsOpen(true)}
        leaving={leaving === 'connect'}
        keyboardHintId={keyboardHintId}
      />

      {userId ? (
        <DeferredHomeInsights
          view={userProfile.view}
          loading={userProfile.loading}
          error={userProfile.error}
          onRetry={userProfile.retry}
          onUse={insertSuggestion}
          disabled={locked}
          reserve={reserveSuggestions}
        />
      ) : null}
      <GettingStartedChecklist />
      {contextCommand.dialog}
      <DeferredPreTaskSignIn
        offered={Boolean(composerModel.picker.groupActions)}
        target={signInTarget}
        onClose={() => setSignInTarget(null)}
      />
      <NewTaskDialogs
        pluginsOpen={pluginsOpen}
        setPluginsOpen={setPluginsOpen}
        runtime={runtime}
        plugins={plugins}
        setPlugins={setPlugins}
        pluginBlockedReason={pluginBlockedReason}
        skillsOpen={skillsOpen}
        setSkillsOpen={setSkillsOpen}
        config={config}
        selectedSkills={selectedSkills}
        setChosenSkills={skills.setChosenSkills}
      />
      <ComposerProjectDialog
        open={createProjectOpen}
        availableRepos={selectableRepos(config)}
        existingProjectNames={namedProjects.map((item) => item.name)}
        onClose={() => setCreateProjectOpen(false)}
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
        open={createRepositoryOpen}
        onClose={() => setCreateRepositoryOpen(false)}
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
        error={error}
        config={config}
        refreshing={refreshing}
        refreshRepositories={refreshRepositories}
      />
      <FirstVisitSteps shown={firstVisit} />
    </NewTaskFrame>
  );
}
