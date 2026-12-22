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
import { NEW_TASK_PROMPT_ID, useFirstRun } from '../firstRun';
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
import { useComposerDraft } from './useComposerDraft';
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
import { readNewTaskDraft } from './newTaskDraft';
import { newTaskRequest } from './newTaskRequest';
import { pluginGate } from './pluginGate';
import { useBranchChoice, useBranchList } from './useBranchChoice';
import { useRepositoryRequest } from './useRepositoryRequest';
import { FirstVisitSteps } from './FirstVisitSteps';
import { NewTaskContextBar, useEnvironmentSummary } from './NewTaskContextBar';
import { NewTaskDialogs } from './NewTaskDialogs';
import { NewTaskFrame, NewTaskHeading, NewTaskSkeleton } from './NewTaskHeading';
import { NewTaskNotices } from './NewTaskNotices';
import { SourceControlNotice } from './SourceControlNotice';
import { canRunInRepository, selectableRepos } from './repositoryChoice';
import { ComposerModeNotices, PlanHint } from './SubscriptionMode';
import { useFocusOnArrival } from './useFocusOnArrival';
import { useComposerMode } from './useComposerMode';
import { useComposerModel } from './useComposerModel';
import { useEnvironmentStatus } from './useEnvironmentStatus';
import { EnvironmentPicker, type EnvironmentSelection } from '../environment/EnvironmentPicker';
import { UserHomeInsights } from './UserHomeInsights';
import { useUserHomeProfile } from './useUserHomeProfile';
import { AUTO_GROW_CLASS, useAutoGrow } from './useAutoGrow';
import { useStarterInsert } from './suggestionStarter';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { useMountedRef } from '@/lib/useMountedRef';
import { useAgentReads } from '../AgentReadProvider';
import { openCreatedTask } from '../taskOpening';
import { ErrorText } from '@/components/ui/ErrorText';

// New-task composer (the /agents index state). Runtime × model are first-class
// (BYOA × BYOM is the product), so one chip always says which pair runs; the
// pickers behind it are a choice the defaults have already made.
//
// Everything here is read from the backend rather than written into the markup.
// The previous version showed a repository, a branch, a runtime and a model as
// fixed labels and then submitted different hardcoded values, so the screen
// described a job nobody was running; and it showed those controls whether or
// not any source control was connected, so it looked ready when nothing it
// produced could run.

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
  // A create made before New task was opened again can land while it shows
  // that task's text, which Run would then create a second time.
  const draftStore = useComposerDraft({
    userId,
    threadId: 'new-task',
    onSentElsewhere: () => setTask(''),
  });
  const mounted = useMountedRef();
  // Restore this account's unsent text and settings on any return to New task.
  // The draft noted before a trip to GitHub fills in when none was saved here.
  const [draft] = useState(() => {
    const saved = readNewTaskDraft(draftStore.value);
    const returning = peekComposerDraft(userId);
    return saved ?? (returning ? { ...returning, effort: '', branch: '', plugins: [] } : null);
  });
  const [task, setTask] = useState(() => draft?.task ?? '');
  const skillLibrary = useSkillLibrary();
  const [chosenSkills, setChosenSkills] = useState<SelectedSkillApi[] | null>(null);
  const selectedSkills =
    chosenSkills ?? skillLibrary.skills.filter((skill) => skill.default_enabled);
  const pendingSkillDefaults =
    chosenSkills === null && (skillLibrary.loading || !!skillLibrary.error);
  // The attach menu's own state. What this message will carry, as opposed to
  // how it runs; an untouched composer sends neither `skill_ids` nor a goal.
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [plugins, setPlugins] = useState<AgentPluginInputApi[]>(() => draft?.plugins ?? []);
  const [pluginsOpen, setPluginsOpen] = useState(false);
  // What to say when `/goal` was typed with nothing after it. Guidance, not a
  // failure: nothing was created and nothing was sent.
  const [goalHint, setGoalHint] = useState<string | null>(null);
  const contextCommand = useContextCommandDialog(() => taskBox.current?.focus());
  const [dropping, setDropping] = useState(false);
  // Drops whose folders are still being walked; their files are not attached yet.
  const [readingDrops, setReadingDrops] = useState(0);
  const taskBox = useRef<HTMLTextAreaElement>(null);
  const composerFrame = useRef<HTMLDivElement>(null);
  // Three lines high at rest, as the page's subject; it grows from there.
  useAutoGrow(taskBox, task, 3);
  const insertSuggestion = useStarterInsert(taskBox, setTask);
  const [config, setConfig] = useState<AgentConfigApi | null>(null);
  // Empty until the owner picks one. A task changes a real repository, so
  // where it runs is never a default — see RepositoryPicker. The one exception
  // is the temporary workspace (`TEMPORARY_WORKSPACE`), which changes no
  // repository at all: with no repository to choose from it is chosen.
  const [repo, setRepo] = useState(draft?.repo ?? '');
  const temporary = repo === TEMPORARY_WORKSPACE;
  // Loading until the picker reports for this repository, not the last one.
  const [environmentStatus, setEnvironmentStatus] = useEnvironmentStatus(repo);
  const [environmentSelection, setEnvironmentSelection] = useState<EnvironmentSelection | null>(
    null,
  );
  const [environmentOpen, setEnvironmentOpen] = useState(false);
  const environmentSummary = useEnvironmentSummary();
  const [repoPickerOpen, setRepoPickerOpen] = useState(false);
  // Enter with no repository opens the picker; the choice then hands the caret
  // back to the task, so a second Enter sends it.
  const [repoPickerFromTask, setRepoPickerFromTask] = useState(false);
  // A repository asked for by the link that opened this page, which this
  // account cannot use. Said out loud rather than swapped for another one.
  const [unavailableRepo, setUnavailableRepo] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [createRepositoryOpen, setCreateRepositoryOpen] = useState(false);
  // Which trip to GitHub is starting: connecting, or adding repository access.
  const [leaving, setLeaving] = useState<'connect' | 'manage' | null>(null);
  const keyboardHintId = useId();
  // Someone with no conversation yet is told, in one line, what a task becomes.
  const { newcomer: firstVisit, configRead } = useFirstRun();
  const branchChoice = useBranchChoice(draft);
  const { branches, branch, setBranch, branchOptionsRepo } = branchChoice;
  // Models on a connection, or the owner's own plan with an agent's vendor.
  const modes = useComposerMode(config, draft);
  const { mode, runtime, setRuntime } = modes;
  const composerModel = useComposerModel(draft, runtime, mode, modes.switchMode);
  const { draftFields, requestFields, adoptModels, missingModel } = composerModel;
  const { model, connectionId } = composerModel.choice;
  const [effort, setEffort] = useState(draft?.effort ?? '');
  const [settingsOpen, setSettingsOpen] = useState(false);
  // A rewrite in flight, or its questions or result waiting, keeps the options open.
  const [rewriting, setRewriting] = useState(false);
  const options = useComposerOptions(rewriting);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const attachments = useAttachments(t, config?.attachment_limits);
  const mcp = useComposerMcp(t);
  const ssh = useComposerSsh();
  const saveDraft = draftStore.setValue;
  const savedBranch =
    branchOptionsRepo === repo ? branch : draft?.repo === repo ? draft.branch : '';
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
  const draftValue = draftFor(repo);
  useEffect(() => saveDraft(draftValue), [saveDraft, draftValue]);
  const goalCommand = useGoalCommand({
    value: task,
    setValue: setTask,
    focusComposer: () => taskBox.current?.focus(),
    onNeedsObjective: () => setGoalHint(t('goal.needsObjective')),
    onApply: applyGoalObjective,
    onError: setError,
    onContext: contextCommand.open,
  });

  // The config fetch runs once on mount, but its fallback message has to be
  // translated. Depending on `t` would refetch the config every time the
  // language changed; a ref keeps the effect's dependency list honest.
  const tRef = useRef(t);
  tRef.current = t;

  const applyConfig = useCallback(
    (cfg: AgentConfigApi) => {
      setConfig(cfg);
      // The Getting started checklist under the box ticks from the same answer.
      configRead(cfg);
      adoptModels(cfg);
      // A re-read keeps every choice still on offer and drops only the ones that
      // are not. A repository is never filled in: see useRepositoryRequest
      // below. With no repository on offer — GitHub not connected, down, or
      // giving the App none — the temporary workspace is the only place a task
      // can run, and it changes no real repository, so it is chosen.
      const repos = selectableRepos(cfg);
      setRepo((current) =>
        current === TEMPORARY_WORKSPACE || (current && repos.includes(current))
          ? current
          : repos.length === 0
            ? TEMPORARY_WORKSPACE
            : '',
      );
      // None kept: the mode's first agent (`useComposerMode`).
      setRuntime((current) => (current && cfg.runtimes.includes(current) ? current : ''));
    },
    [adoptModels, configRead, setRuntime],
  );

  useRepositoryRequest({
    initialRepo,
    config,
    draft,
    setRuntime,
    setRepo,
    setUnavailableRepo,
    setRepoPickerFromTask,
    setRepoPickerOpen,
  });

  useEffect(() => {
    if (draft) forgetComposerDraft(userId);
  }, [draft, userId]);

  const githubUnavailable = config?.github_load_status === 'unavailable';
  const {
    loading,
    refreshing: configRefreshing,
    refresh: refreshConfig,
  } = useComposerConfig(
    applyConfig,
    (cause) => {
      setConfig((current) => (current?.github_load_status === 'unavailable' ? current : null));
      setError(say(tRef.current, failure(cause, 'composer.loadConfigFailed')));
    },
    githubUnavailable,
  );

  // Auto, or a level the (runtime, model) pair's provider declares; a switch
  // to a pair without the chosen level puts it back on Auto, visibly.
  const effortChoice = useOfferedEffort(config, runtime, model, connectionId, effort, setEffort);

  useBranchList(branchChoice, repo, temporary, config, draft);

  const { pluginsSupported, pluginBlockedReason, pluginsBlocked } = pluginGate(
    config,
    runtime,
    plugins,
    t,
  );

  const disconnected = config?.github_connected === false;
  // Whether the owner can go and connect GitHub right now. Nobody needs to:
  // without a repository a task runs in a temporary workspace.
  const canConnect = Boolean(config?.github_install_url) && !githubUnavailable;
  // A configured App that failed to load stops every new task, a temporary
  // workspace's too: the create endpoint answers 503 until it is back. The
  // composer looks again by itself (above), so there is nothing to do but wait.
  const locked = githubUnavailable;
  // Connected, and GitHub has given the App no repository yet: a step still to
  // take, not a connection to make again.
  const noRepositories = config?.github_connected === true && config.repos.length === 0;
  const busy = submitting || goalCommand.busy || Boolean(repo && environmentStatus === 'loading');
  const missingRepository = config?.github_connected === true && !repo;
  const canRun =
    canRunInRepository(config, repo, configRefreshing) &&
    task.trim().length > 0 &&
    !busy &&
    !(repo && !environmentSelection && environmentStatus !== 'error') &&
    // A file still in flight has no id yet. Running now would queue a job
    // without the attachment the user can see on screen.
    !attachments.uploading &&
    // Nor while a dropped folder is still being read, before its files exist.
    readingDrops === 0 &&
    !pluginsBlocked &&
    Boolean(repo && runtime && model);
  useFocusOnArrival(taskBox, { loaded: !loading, locked });

  /**
   * Go to GitHub for one step and come back here with the draft intact.
   *
   * Straight to GitHub, and back here rather than to the integrations
   * settings, away from the task the owner was writing.
   */
  async function goToGitHub(kind: 'connect' | 'manage') {
    setLeaving(kind);
    setError(null);
    // Either trip is for a repository: come back to the picker, not to the
    // temporary workspace the owner is leaving to get one.
    if (temporary) saveDraft(draftFor(''));
    rememberReturn(
      // Not back to the temporary workspaces' folder: its link asks for a
      // temporary workspace again, ahead of the draft that asks where to run.
      initialRepo && initialRepo !== TEMPORARY_WORKSPACE
        ? `/?repo=${encodeURIComponent(initialRepo)}`
        : '/',
      { task, repo: temporary ? '' : repo, runtime, ...draftFields },
      userId,
    );
    try {
      const url = await githubAccessUrl(kind);
      if (url) {
        leaveFor(url);
        return;
      }
      router.push('/settings/integrations');
    } catch (cause: unknown) {
      setError(say(t, failure(cause, 'composer.loadConfigFailed')));
    }
    setLeaving(null);
  }

  // A trip asked for elsewhere on the page — the sidebar's getting-started
  // step — leaves from here, so the draft in this box goes with it.
  const goToGitHubRef = useRef(goToGitHub);
  goToGitHubRef.current = goToGitHub;
  useEffect(() => onGitHubAccessRequest((kind) => void goToGitHubRef.current(kind)), []);

  function openRepositoryPicker(fromTask: boolean) {
    setRepoPickerFromTask(fromTask);
    setRepoPickerOpen(true);
  }

  function chooseRepository(next: string) {
    setRepo(next);
    setUnavailableRepo(null);
  }

  /**
   * Read the repository list again, for a repository just given to the App.
   * GitHub is the one that changed, so this is a re-read and nothing more:
   * every choice still on offer survives it.
   */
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

  /**
   * The plus menu's Goal row: put `/goal ` in the box and leave the caret after
   * it, so the interaction is typing where the owner was already typing.
   *
   * There is nothing else for the row to open. A goal is an objective and the
   * band above the messages manages it afterwards, so a dialog here would be a
   * second place to say the same one thing — and the one the owner has to
   * dismiss before they can type the sentence they came to type.
   */
  function insertGoalCommand() {
    setGoalHint(null);
    setTask(withGoalCommand);
    taskBox.current?.focus();
  }

  // What Run and `/goal` send: see newTaskRequest.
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
        branch,
        environmentSelection,
        effort,
      },
      prompt,
      goal,
    );
  }

  /**
   * `/goal <objective>` on a task that does not exist yet.
   *
   * **One request, one task.** The objective is the first turn's content *and*
   * the condition that continues it, so the run starts working instead of
   * waiting for a second message saying "begin"; and because it is one call,
   * the command cannot leave a task behind if it fails. A refused creation is
   * thrown rather than drawn here — the command reports it and keeps the text,
   * because the retry is the same command.
   *
   * No `max_rounds`: the goal the owner asked for has no round limit. The field
   * is absent from the request rather than filled with a number, because
   * "unlimited" is the absence of a bound and a large number is not.
   */
  async function applyGoalObjective(objective: string): Promise<void> {
    if (pluginsBlocked) throw new Error(pluginBlockedReason);
    const snapshot = draftStore.capture();
    setGoalHint(null);
    const job = await attachments.whileSending(
      createAgentJob(requestBody(objective, { objective }), { account: userId }),
    );
    draftStore.acknowledge(snapshot);
    openCreated(job, objective);
  }

  /**
   * Go to the task just created from `sent`. Its page reads it beside the
   * route's own request, and shows its title, and with `firstMessage` the
   * message, until the conversation has loaded (`openCreatedTask`).
   */
  function openCreated(job: AgentJobApi, sent: string, firstMessage = false) {
    if (!mounted.current) return;
    reads.prefetch(job.id, { opening: true });
    openCreatedTask(job, sent, { firstMessage });
    router.push(`/${job.id}`);
  }

  async function run() {
    if (!canRun) {
      // Ask where to run, or point at the empty model, rather than ignore the
      // key. Nothing is sent until both have actually been chosen.
      if (missingRepository && task.trim() && !busy) openRepositoryPicker(true);
      else if (missingModel && !busy) setSettingsOpen(true);
      return;
    }
    // A command is not a message. It runs the thing it names and, when that
    // succeeds, leaves nothing in the box to send to the model.
    if (await goalCommand.submit()) return;
    setSubmitting(true);
    setError(null);
    try {
      const snapshot = draftStore.capture();
      const job = await attachments.whileSending(
        createAgentJob(requestBody(task.trim()), { account: userId }),
      );
      draftStore.acknowledge(snapshot);
      openCreated(job, task.trim(), true);
    } catch (cause: unknown) {
      setError(say(t, failure(cause, 'composer.startFailed')));
      setSubmitting(false);
    }
  }

  // Someone who has run tasks has suggestions coming; their room is kept
  // from the first paint, so the centred column does not move under them.
  const reserveSuggestions = !firstVisit;
  if (loading) return <NewTaskSkeleton suggestions={reserveSuggestions} />;

  return (
    // The task box is the page: under the avatar and the heading it starts in
    // the top two fifths of a laptop's screen with its controls and Run above
    // the fold, and on a phone's first screen. Only what must come first (a
    // model to set up, GitHub to wait for) is drawn between the heading and
    // the box. The heading, the box and the suggestions come in one after
    // another; the box fades in where it stands.
    <NewTaskFrame>
      <NewTaskHeading view={userProfile.view} temporary={temporary} firstVisit={firstVisit} />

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
        // Dropping onto the composer is the other way in, and the only one that
        // takes files and folders in a single gesture — a file input can offer
        // one or the other, never both.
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
        className={`ui-composer ui-composer-hero ui-welcome-enter-box ${dropping ? 'ui-composer-dropping' : ''} ${locked || noRepositories ? 'mt-3' : 'mt-8'} ${locked ? 'bg-surface-muted' : ''}`}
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
              // The menu owns the keys while it is showing: Enter confirms the
              // highlighted command instead of sending half of one to the model.
              if (goalCommand.onKeyDown(event)) return;
              if (!isComposerSubmit(event)) return;
              event.preventDefault();
              void run();
            }}
            // A command is being chosen, so the list is the box's own popup and
            // the highlighted row is named to it — the caret never leaves here.
            // `aria-expanded` is deliberately not used: the textbox role does not
            // support it, and `aria-controls` pointing at a list that is only in
            // the DOM while it is open says the same thing without lying.
            aria-autocomplete="list"
            aria-controls={goalCommand.open ? goalCommand.menuId : undefined}
            aria-activedescendant={goalCommand.activeId}
            // Named on the box itself, in the heading's words. The placeholder
            // shows what a task looks like; it goes at the first key, so it is
            // never run as one.
            id={NEW_TASK_PROMPT_ID}
            disabled={locked}
            aria-label={t('composer.heading')}
            placeholder={t('composer.placeholder')}
            aria-describedby={modes.describedBy(keyboardHintId)}
            className={`block min-h-24 w-full rounded-t-[15px] border-0 bg-transparent px-5 pb-1.5 pt-[18px] text-base leading-6 tracking-[-0.006em] text-foreground placeholder:text-muted focus:outline-none focus:ring-0 disabled:cursor-not-allowed ${AUTO_GROW_CLASS}`}
          />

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
          {/* One row under the text, in the same surface: what the task
            carries and how its prompt is worded, where it runs, how, and Run.
            It wraps by the composer's own width, so nothing scrolls sideways
            or hides behind Run; in a narrow box the run settings chip takes
            the second row with Run. */}
          <div className="p-2">
            <div className="flex min-w-0 flex-wrap items-center gap-0.5">
              {/* Their tooltips go below, clear of the text. */}
              <ComposerPlusMenu
                toolbar
                tooltipSide="below"
                disabled={busy}
                onOpen={goalCommand.dismiss}
                onFiles={attachments.add}
                onOpenSkills={() => setSkillsOpen(true)}
                skillSummary={
                  pendingSkillDefaults ? t('attach.skillsDefaults') : String(selectedSkills.length)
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
                // Repository access is GitHub's to give; until it is connected
                // the picker offers the connection instead of managing any.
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
                  onChange={setBranch}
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

      {/* Connecting GitHub is offered once, in the repository menu, where a
          repository is chosen; a task runs without it meanwhile. */}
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
      {firstVisit && <FirstVisitSteps />}
    </NewTaskFrame>
  );
}
