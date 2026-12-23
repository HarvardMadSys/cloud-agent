'use client';

import { useRouter } from 'next/navigation';
import { useCallback, useEffect, useId, useRef, useState, type CSSProperties } from 'react';
import { createAgentJob } from '@/lib/api/agents';
import type {
  AgentConfigApi,
  AgentJobApi,
  AgentPluginInputApi,
  CreateAgentJobRequest,
  GoalInputApi,
} from '@/lib/api/agents';
import { isComposerSubmit } from './composerKeys';
import { isFirstVisit, NEW_TASK_PROMPT_ID, useFirstRun } from '../firstRun';
import { GettingStartedChecklist } from './GettingStartedChecklist';
import { githubAccessUrl, leaveFor } from '../githubAccess';
import {
  forgetComposerDraft,
  onGitHubAccessRequest,
  peekComposerDraft,
  rememberReturn,
} from '../githubReturn';
import { useComposerConfig } from './useComposerConfig';
import { useOfferedEffort } from './effort';
import { useAuth, useT } from '@/components/providers';
import { failure, say } from '@/lib/i18n/translate';
import { useComposerDraft, type ComposerDraftSnapshot } from './useComposerDraft';
import { Picker } from './Picker';
import { PromptRewrite } from './PromptRewrite';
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
import { ComposerCommandMenu } from './ComposerCommandMenu';
import { withGoalCommand } from './composerCommands';
import { useContextCommandDialog } from '../context/ContextCommandDialog';
import { AttachmentStrip } from '../attachments/AttachmentStrip';
import { useAttachments } from '../attachments/useAttachments';
import { droppedFiles } from '../attachments/droppedFiles';
import { filesFromDataTransfer } from '@/lib/dataTransferFiles';
import { useGoalCommand } from '../goal/useGoalCommand';
import { mcpBlockedReason, useComposerMcp } from '../mcp/useComposerMcp';
import { useComposerSsh } from '../ssh/useComposerSsh';
import { useSkillLibrary } from '../skills/useSkillLibrary';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { draftTaskText, readNewTaskDraft } from './newTaskDraft';
import { newTaskRequest } from './newTaskRequest';
import { pluginGate } from './pluginGate';
import { branchListNote, ownBranch, useBranchChoice, useBranchList } from './useBranchChoice';
import { useRepositoryChoice } from './useRepositoryChoice';
import { useRepositoryRequest } from './useRepositoryRequest';
import { FirstVisitSteps } from './FirstVisitSteps';
import { NewTaskContextBar, useEnvironmentSummary } from './NewTaskContextBar';
import { NewTaskDialogs } from './NewTaskDialogs';
import { NewTaskFrame, NewTaskHeading } from './NewTaskHeading';
import { NewTaskNotices } from './NewTaskNotices';
import { SourceControlNotice } from './SourceControlNotice';
import { canRunInRepository, selectableRepos } from './repositoryChoice';
import { forgetComposerConfig } from './keptComposerConfig';
import { ComposerModeNotices, PlanHint } from './SubscriptionMode';
import { TASK_PROMPT, taskBoxClass, TaskControlsOutline } from './taskBox';
import { useFocusOnArrival } from './useFocusOnArrival';
import { useTypedTask } from './useTypedTask';
import { useComposerMode } from './useComposerMode';
import { useComposerModel } from './useComposerModel';
import { useEnvironmentStatus } from './useEnvironmentStatus';
import { EnvironmentPicker, type EnvironmentSelection } from '../environment/EnvironmentPicker';
import { UserAvatar } from './UserAvatar';
import { UserHomeInsights } from './UserHomeInsights';
import { useUserHomeProfile } from './useUserHomeProfile';
import { AUTO_GROW_CLASS, useAutoGrow } from './useAutoGrow';
import { useStarterInsert } from './suggestionStarter';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { useMountedRef } from '@/lib/useMountedRef';
import { useAgentReads } from '../AgentReadProvider';
import { useWasDrawn } from '../opening';
import { openCreatedTask } from '../taskOpening';
import { ErrorText } from '@/components/ui/ErrorText';

export function TaskComposer({ initialRepo }: { initialRepo?: string }) {
  const { state } = useAuth();
  const userId = state.user?.id;
  return (
    <TaskComposerContent key={userId ?? 'anonymous'} userId={userId} initialRepo={initialRepo} />
  );
}

function TaskComposerContent({ initialRepo, userId }: { initialRepo?: string; userId?: string }) {
  const router = useRouter();
  const reads = useAgentReads();
  const t = useT();
  const userProfile = useUserHomeProfile(userId);
  // A create made before New task was opened again can land while it shows that task's text, which
  // Run would then create a second time.
  const draftStore = useComposerDraft({
    userId,
    threadId: 'new-task',
    onSentElsewhere: () => setTask(''),
    messageOf: draftTaskText,
  });
  const mounted = useMountedRef();
  // The draft noted before a trip to GitHub fills in when none was saved here.
  const [draft] = useState(() => {
    const saved = readNewTaskDraft(draftStore.value);
    const returning = peekComposerDraft(userId);
    return saved ?? (returning ? { ...returning, effort: '', branch: '', plugins: [] } : null);
  });
  const [task, setTask] = useState(() => draft?.task ?? '');
  const skillLibrary = useSkillLibrary(userId);
  const [chosenSkills, setChosenSkills] = useState<SelectedSkillApi[] | null>(null);
  const selectedSkills =
    chosenSkills ?? skillLibrary.skills.filter((skill) => skill.default_enabled);
  const pendingSkillDefaults =
    chosenSkills === null && (skillLibrary.loading || !!skillLibrary.error);
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [plugins, setPlugins] = useState<AgentPluginInputApi[]>(() => draft?.plugins ?? []);
  const [pluginsOpen, setPluginsOpen] = useState(false);
  const [goalHint, setGoalHint] = useState<string | null>(null);
  const contextCommand = useContextCommandDialog(() => taskBox.current?.focus());
  const [dropping, setDropping] = useState(false);
  // Drops whose folders are still being walked; their files are not attached yet.
  const [readingDrops, setReadingDrops] = useState(0);
  const taskBox = useRef<HTMLTextAreaElement>(null);
  const composerFrame = useRef<HTMLDivElement>(null);
  useAutoGrow(taskBox, task, 3);
  useTypedTask(taskBox, userId, task, setTask);
  const still = useWasDrawn();
  const insertSuggestion = useStarterInsert(taskBox, setTask);
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  // The config is the account's last answer, and the read that confirms it is on its way.
  const [provisional, setProvisional] = useState(false);
  const repository = useRepositoryChoice(draft?.repo, config, provisional, initialRepo);
  const { repo, setRepo } = repository;
  const temporary = repo === TEMPORARY_WORKSPACE;
  // Loading until the picker reports for this repository, not the last one.
  const [environmentStatus, setEnvironmentStatus] = useEnvironmentStatus(repo);
  const [environmentSelection, setEnvironmentSelection] = useState<EnvironmentSelection | null>(
    null,
  );
  const [environmentOpen, setEnvironmentOpen] = useState(false);
  const environmentSummary = useEnvironmentSummary();
  const [repoPickerOpen, setRepoPickerOpen] = useState(false);
  // Enter with no repository opens the picker; the choice then hands the caret back to the task.
  const [repoPickerFromTask, setRepoPickerFromTask] = useState(false);
  // A repository the opening link asked for that this account cannot use.
  const [unavailableRepo, setUnavailableRepo] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [createRepositoryOpen, setCreateRepositoryOpen] = useState(false);
  const [leaving, setLeaving] = useState<'connect' | 'manage' | null>(null);
  const keyboardHintId = useId();
  const firstRun = useFirstRun();
  const { configRead } = firstRun;
  const branchChoice = useBranchChoice(draft);
  const { branches, branch, branchOptionsRepo } = branchChoice;
  const modes = useComposerMode(config, draft);
  const { mode, runtime, setRuntime } = modes;
  const composerModel = useComposerModel(draft, runtime, mode, modes.switchMode);
  const { draftFields, requestFields, adoptModels, missingModel } = composerModel;
  const { model, connectionId } = composerModel.choice;
  const [effort, setEffort] = useState(draft?.effort ?? '');
  const [settingsOpen, setSettingsOpen] = useState(false);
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
      ...modes.draftFields,
      runtime,
      ...draftFields,
      effort,
      branch: savedBranch,
      plugins,
    });
  const draftValue = draftFor(repository.held);
  // The text of the task just created, which the box shows until its page opens. Saving it again
  // for a change elsewhere would offer the running task as a new one.
  const createdFrom = useRef<string | null>(null);
  useEffect(() => {
    if (createdFrom.current === task) return;
    createdFrom.current = null;
    saveDraft(draftValue);
  }, [saveDraft, draftValue, task]);
  const goalCommand = useGoalCommand({
    value: task,
    setValue: setTask,
    focusComposer: () => taskBox.current?.focus(),
    onNeedsObjective: () => setGoalHint(t('goal.needsObjective')),
    onApply: applyGoalObjective,
    onError: setError,
    onContext: contextCommand.open,
  });

  // Depending on `t` would refetch the config on every language change.
  const tRef = useRef(t);
  tRef.current = t;

  const applyConfig = useCallback(
    (cfg: AgentConfigApi, kept = false) => {
      // This locks the box, and a browser may keep the caret in it, where every key is lost.
      if (cfg.github_load_status === 'unavailable') taskBox.current?.blur();
      setConfig(cfg);
      setProvisional(kept);
      adoptModels(cfg, kept);
      // What a kept answer does not offer may have been added since: it takes no choice away.
      if (kept) return;
      configRead(cfg);
      // A re-read keeps every choice still on offer and drops only the others.
      const repos = selectableRepos(cfg);
      setRepo((current) =>
        current === TEMPORARY_WORKSPACE || (current && repos.includes(current))
          ? current
          : repos.length === 0
            ? TEMPORARY_WORKSPACE
            : '',
      );
      setRuntime((current) => (current && cfg.runtimes.includes(current) ? current : ''));
    },
    [adoptModels, configRead, setRepo, setRuntime],
  );

  useRepositoryRequest({
    initialRepo,
    config,
    provisional,
    chosen: repository.chosen,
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

  // A configured App that failed to load stops every new task, a temporary workspace's too: the
  // create endpoint answers 503 until it is back.
  const locked = config?.github_load_status === 'unavailable';
  const {
    loading,
    refreshing: configRefreshing,
    refresh: refreshConfig,
  } = useComposerConfig(
    applyConfig,
    (cause) => {
      setProvisional(false);
      setConfig((current) => (current?.github_load_status === 'unavailable' ? current : null));
      setError(say(tRef.current, failure(cause, 'composer.loadConfigFailed')));
    },
    locked,
    userId,
    // However recent, the kept answer can predate the owner's newest turn, whose model a new task
    // starts on.
    true,
  );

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

  const disconnected = config?.github_connected === false;
  const canConnect = Boolean(config?.github_install_url) && !locked;
  // Connected, but the App has been given no repository yet.
  const noRepositories = config?.github_connected === true && config.repos.length === 0;
  const busy = submitting || goalCommand.busy || Boolean(repo && environmentStatus === 'loading');
  const missingRepository = config?.github_connected === true && !repo;
  const canRun =
    canRunInRepository(config, repo, configRefreshing) &&
    task.trim().length > 0 &&
    !busy &&
    !(repo && !environmentSelection && environmentStatus !== 'error') &&
    // A file still in flight has no id yet: running now would queue a job without the attachment.
    !attachments.uploading &&
    readingDrops === 0 &&
    !pluginsBlocked &&
    Boolean(repo && runtime && model);
  useFocusOnArrival(taskBox, locked);

  /** Go to GitHub for one step and come back here with the draft intact. */
  async function goToGitHub(kind: 'connect' | 'manage') {
    setLeaving(kind);
    setError(null);
    // Either trip is for a repository: come back to the picker, not to the temporary workspace.
    if (temporary) saveDraft(draftFor(''));
    rememberReturn(
      // A temporary workspace's link would ask for one again, ahead of the draft.
      initialRepo && initialRepo !== TEMPORARY_WORKSPACE
        ? `/?repo=${encodeURIComponent(initialRepo)}`
        : '/',
      { task, repo: temporary ? '' : repo, runtime, ...draftFields },
      userId,
    );
    try {
      const url = await githubAccessUrl(kind);
      if (url) {
        // The trip changes what the account's last answer says.
        forgetComposerConfig();
        leaveFor(url);
        return;
      }
      router.push('/settings/integrations');
    } catch (cause: unknown) {
      setError(say(t, failure(cause, 'composer.loadConfigFailed')));
    }
    setLeaving(null);
  }

  // The sidebar's getting-started step leaves from here, so the draft goes with it.
  const goToGitHubRef = useRef(goToGitHub);
  goToGitHubRef.current = goToGitHub;
  useEffect(() => onGitHubAccessRequest((kind) => void goToGitHubRef.current(kind)), []);

  function openRepositoryPicker(fromTask: boolean) {
    setRepoPickerFromTask(fromTask);
    setRepoPickerOpen(true);
  }

  function chooseRepository(next: string) {
    repository.pickRepo(next);
    setUnavailableRepo(null);
  }

  /** Read the repository list again, for a repository just given to the App. */
  async function refreshRepositories() {
    setRefreshing(true);
    const cfg = await refreshConfig({ fresh: true });
    if (cfg) {
      setError(null);
      if (unavailableRepo && cfg.repos.includes(unavailableRepo)) {
        setRepo(unavailableRepo);
        setUnavailableRepo(null);
      }
    }
    setRefreshing(false);
  }

  function insertGoalCommand() {
    setGoalHint(null);
    setTask(withGoalCommand);
    taskBox.current?.focus();
  }

  function requestBody(prompt: string, goal?: GoalInputApi): CreateAgentJobRequest {
    return newTaskRequest(
      {
        temporary,
        repo,
        chosenSkills,
        attachments,
        mcp,
        ssh,
        plugins,
        runtime,
        requestFields,
        // `branch` is empty until the list is read; the owner's own pick need not wait for it. A
        // temporary workspace has no branch, though a draft carried from one may name it.
        branch: temporary || branchOptionsRepo === repo ? branch : savedBranch,
        environmentSelection,
        effort,
      },
      prompt,
      goal,
    );
  }

  /**
   * `/goal <objective>` on a task that does not exist yet: one request, so a failure leaves no task
   * behind. A refused creation is thrown; the command reports it and keeps the text. No
   * `max_rounds`: an absent bound is what "unlimited" means.
   */
  async function applyGoalObjective(objective: string): Promise<void> {
    if (pluginsBlocked) throw new Error(pluginBlockedReason);
    const snapshot = draftStore.capture();
    setGoalHint(null);
    const job = await attachments.whileSending(
      createAgentJob(requestBody(objective, { objective }), { account: userId }),
    );
    acceptDraft(snapshot);
    openCreated(job, objective);
  }

  /** The task written in `sent` exists: its draft goes. */
  function acceptDraft(sent: ComposerDraftSnapshot) {
    createdFrom.current = draftTaskText(sent.value);
    draftStore.acknowledge(sent);
  }

  /**
   * Go to the task just created from `sent`, which its page shows until the conversation has
   * loaded.
   */
  function openCreated(job: AgentJobApi, sent: string, firstMessage = false) {
    if (!mounted.current) return;
    reads.prefetch(job.id, { opening: true });
    openCreatedTask(job, sent, { firstMessage });
    router.push(`/${job.id}`);
  }

  async function run() {
    if (!canRun) {
      if (missingRepository && task.trim() && !busy) openRepositoryPicker(true);
      else if (missingModel && !busy) setSettingsOpen(true);
      return;
    }
    if (await goalCommand.submit()) return;
    setSubmitting(true);
    setError(null);
    try {
      const snapshot = draftStore.capture();
      const job = await attachments.whileSending(
        createAgentJob(requestBody(task.trim()), { account: userId }),
      );
      acceptDraft(snapshot);
      openCreated(job, task.trim(), true);
    } catch (cause: unknown) {
      setError(say(t, failure(cause, 'composer.startFailed')));
      setSubmitting(false);
    }
  }

  const firstVisit = !loading && isFirstVisit(firstRun);
  // Keep room for the coming suggestions from the first paint, so the centred column does not move.
  const reserveSuggestions = !firstVisit;

  return (
    <NewTaskFrame>
      <NewTaskHeading
        avatar={<UserAvatar view={userProfile.view} />}
        temporary={temporary}
        firstVisit={firstVisit}
        still={still}
      />

      <ComposerModeNotices config={config} modes={modes} />

      <SourceControlNotice
        locked={locked}
        noRepositories={noRepositories}
        leaving={leaving}
        submitting={submitting}
        goToGitHub={goToGitHub}
        setCreateRepositoryOpen={setCreateRepositoryOpen}
      />

      <div
        ref={composerFrame}
        aria-disabled={locked || undefined}
        onDragOver={(event) => {
          if (locked || !event.dataTransfer.types.includes('Files')) return;
          event.preventDefault();
          setDropping(true);
        }}
        onDragLeave={(event) => {
          if (event.currentTarget.contains(event.relatedTarget as Node | null)) return;
          setDropping(false);
        }}
        onDrop={(event) => {
          if (locked) return;
          event.preventDefault();
          setDropping(false);
          setReadingDrops((count) => count + 1);
          void filesFromDataTransfer(event.dataTransfer)
            .then((dropped) => attachments.add(droppedFiles(dropped, setError, t)))
            .catch(() => setError(t('attach.dropFailed')))
            .finally(() => setReadingDrops((count) => count - 1));
        }}
        style={{ '--ui-welcome-order': 1 } as CSSProperties}
        className={`${taskBoxClass(still)} ${dropping ? 'ui-composer-dropping' : ''} ${locked || noRepositories ? 'mt-3' : 'mt-8'} ${locked ? 'bg-surface-muted' : ''}`}
      >
        <ComposerFrame.Provider value={composerFrame}>
          <ComposerCommandMenu
            id={goalCommand.menuId}
            entries={goalCommand.entries}
            activeIndex={goalCommand.activeIndex}
            onHighlight={goalCommand.onHighlight}
            onChoose={goalCommand.onChoose}
          />
          <AttachmentStrip
            entries={attachments.entries}
            onRemove={attachments.remove}
            disabled={submitting}
          />

          <textarea
            ref={taskBox}
            rows={3}
            value={task}
            onPaste={(event) => {
              if (locked || busy) return;
              attachments.onPaste(event);
            }}
            onChange={(event) => {
              setTask(event.target.value);
              if (goalHint) setGoalHint(null);
            }}
            onKeyDown={(event) => {
              // While the menu shows, Enter confirms the highlighted command instead of sending.
              if (goalCommand.onKeyDown(event)) return;
              if (!isComposerSubmit(event)) return;
              event.preventDefault();
              void run();
            }}
            // The caret never leaves the box, so the highlighted row is named to it. No `aria-
            // expanded`: the textbox role does not support it.
            aria-autocomplete="list"
            aria-controls={goalCommand.open ? goalCommand.menuId : undefined}
            aria-activedescendant={goalCommand.activeId}
            id={NEW_TASK_PROMPT_ID}
            disabled={locked}
            aria-label={t('composer.heading')}
            placeholder={t('composer.placeholder')}
            aria-describedby={modes.describedBy(keyboardHintId)}
            className={`${TASK_PROMPT} ${AUTO_GROW_CLASS}`}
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
              <EnvironmentPicker
                key={repo}
                repo={temporary ? '' : repo}
                temporary={temporary}
                open={environmentOpen}
                onClose={() => setEnvironmentOpen(false)}
                onChange={setEnvironmentSelection}
                onStatusChange={setEnvironmentStatus}
                onSummaryChange={environmentSummary.onChange}
              />
              <div className="p-2">
                <div className="flex min-w-0 flex-wrap items-center gap-0.5">
                  <ComposerPlusMenu
                    toolbar
                    tooltipSide="below"
                    disabled={busy}
                    onOpen={goalCommand.dismiss}
                    onFiles={attachments.add}
                    onOpenSkills={() => setSkillsOpen(true)}
                    skillSummary={
                      pendingSkillDefaults
                        ? t('attach.skillsDefaults')
                        : String(selectedSkills.length)
                    }
                    goalSummary={t('commands.goalHint')}
                    onOpenGoal={insertGoalCommand}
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
                    <PromptRewrite
                      {...composerModel.rewrite}
                      value={task}
                      disabled={locked || submitting}
                      onApply={setTask}
                      onActiveChange={setRewriting}
                      focusDraft={() => taskBox.current?.focus()}
                    />
                  </ComposerOptionsPanel>
                  <RepositoryPicker
                    repos={selectableRepos(config)}
                    value={repo}
                    onChange={chooseRepository}
                    open={repoPickerOpen}
                    onOpenChange={(next) => {
                      if (next) openRepositoryPicker(false);
                      else setRepoPickerOpen(false);
                    }}
                    onRefresh={() => void refreshRepositories()}
                    onConfigure={
                      config?.github_install_url ? () => void goToGitHub('manage') : undefined
                    }
                    onCreate={() => {
                      if (!submitting) setCreateRepositoryOpen(true);
                    }}
                    disconnected={disconnected}
                    onConnect={canConnect ? () => void goToGitHub('connect') : undefined}
                    refreshing={refreshing}
                    createDisabled={submitting}
                    returnFocusTo={repoPickerFromTask ? taskBox : undefined}
                  />
                  {temporary ? null : (
                    <Picker
                      toolbar
                      label={t('composer.branch')}
                      value={branch}
                      options={branches}
                      onChange={(next) => branchChoice.pickBranch(repo, next)}
                      note={branchListNote(branchChoice.truncated, t)}
                    />
                  )}
                  <TaskRunSettings
                    open={settingsOpen}
                    onOpenChange={setSettingsOpen}
                    config={config}
                    modes={modes}
                    model={composerModel}
                    effort={{ value: effort, choice: effortChoice, connectionId }}
                  />
                  <RunButton
                    disabled={!canRun}
                    starting={submitting || goalCommand.busy}
                    missing={missingRepository ? 'repository' : missingModel ? 'model' : null}
                    onRun={() => void run()}
                  />
                </div>
                <PlanHint config={config} modes={modes} />
              </div>
            </>
          )}
        </ComposerFrame.Provider>
      </div>

      {pluginsBlocked ? (
        <ErrorText role="alert" className="mt-3 text-center text-sm">
          {pluginBlockedReason}{' '}
          <button type="button" className="underline" onClick={() => setPluginsOpen(true)}>
            {t('plugins.manage')}
          </button>
        </ErrorText>
      ) : null}

      {leaving === 'connect' ? (
        <p role="status" className="mt-3 text-center text-xs leading-5 text-secondary">
          {t('connect.leaving')}
        </p>
      ) : null}

      {/* Not drawn: Run's mark and title say the key. It still describes the box. */}
      <p id={keyboardHintId} hidden>
        {t('composer.keyboardHint')}
      </p>

      {userId ? (
        <UserHomeInsights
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
        setChosenSkills={setChosenSkills}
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
        skillLibrary={skillLibrary}
        goalHint={goalHint}
        unavailableHint={composerModel.unavailableHint}
        unavailableRepo={unavailableRepo}
        disconnected={disconnected}
        error={error}
        config={config}
        refreshing={refreshing}
        refreshRepositories={refreshRepositories}
      />
      <FirstVisitSteps shown={firstVisit} />
    </NewTaskFrame>
  );
}
