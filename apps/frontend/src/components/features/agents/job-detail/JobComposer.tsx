'use client';

import { useT } from '@/components/providers';
import { useApplePlatform } from '@/components/features/settings/keyboardShortcutPreferences';
import { connectionAgentName } from '@/components/features/settings/modelConnectionDisplay';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { chordLabel } from '@/lib/keyboardShortcuts';
import { filesFromDataTransfer } from '@/lib/dataTransferFiles';
import {
  Suspense,
  useId,
  useRef,
  useState,
  type FormEvent,
  type MutableRefObject,
  type ReactNode,
} from 'react';
import { ComposerCommandMenu } from '../composer/ComposerCommandMenu';
import { ComposerDialogLoading } from '../composer/ComposerDialogLoading';
import { ComposerFrame } from '../composer/composerFrame';
import { ComposerPlusMenu } from '../composer/ComposerPlusMenu';
import { ComposerMessageActions, ComposerTextarea } from '../composer/ConversationComposer';
import { AUTO_GROW_CLASS, useAutoGrow } from '../composer/useAutoGrow';
import { LiveAgentStatus } from '../conversation/LiveAgentStatus';
import type { RunState } from '../runState';
import { NativeQuestionPrompt } from '../conversation/NativeQuestionPrompt';
import { PendingMessageQueue } from '../composer/PendingMessageQueue';
import { Picker } from '../composer/Picker';
import { ownerFailureMessage } from '../adapt/jobState';
import { AttachmentStrip } from '../attachments/AttachmentStrip';
import { droppedFiles } from '../attachments/droppedFiles';
import type { useAttachments } from '../attachments/useAttachments';
import { isSteerChord } from '../composer/composerKeys';
import { escapeStopsRunMark } from './escapeStopsRun';
import { hasLostContext, isActiveJobState, workspaceStarted } from '../conversationJob';
import { modelOverride } from '../composer/modelSource';
import { ModelConnectionNotice } from '../composer/ModelConnectionNotice';
import { GoalBar } from '../goal/GoalBar';
import { hasLiveWork } from '../goal/liveWork';
import { useOpenThreadContext } from '../context/threadContextData';
import {
  useGoalCommand,
  type ComposerActions,
  type GoalCommandControls,
} from '../goal/useGoalCommand';
import type { useThreadComposerMcp } from '../mcp/useThreadComposerMcp';
import { useMcpPermissionsDialog } from '../mcp/McpPermissionsDialog';
import type { ComposerSsh } from '../ssh/useComposerSsh';
import type { AgentJob } from '../types';
import {
  useComposerDraftValue,
  useDraftTextBox,
  type ComposerDraftStore,
} from '../composer/useComposerDraft';
import type { usePendingMessages } from '../composer/usePendingMessages';
import { ComposerOptionsButton, ComposerOptionsPanel, useComposerOptions } from './ComposerOptions';
import { ComposerStatusLine, type ComposerTodosControl } from './ComposerStatusLine';
import { ComposerMorph } from './ComposerMorph';
import { composerBox, restingView, useComposerRest } from './composerRest';
import { FollowUpContextBar } from './FollowUpContextBar';
import { SkillSelectionDialog } from './LazyPanels';
import { ContinueInNewTask, SandboxAsleepNote } from './TaskContinuity';
import type { useJobComposerSettings } from './useJobComposerSettings';
import { useCommandReason, useModelCommand } from './useJobCommandActions';
import { effortOverride } from '../composer/effort';
import { EffortPicker } from '../composer/EffortPicker';
import { PromptRewrite } from '../composer/PromptRewrite';
import type { FollowUpSubmission } from './runRecovery';
import type { useJobRunActions } from './useJobRunActions';
import { ErrorText } from '@/components/ui/ErrorText';

/** What the next message runs with, before the model: the thread's harness. */
/**
 * How a draft can join the running turn: steered in, or, when it chose another
 * model or source, queued as the next turn (never answered on the live one).
 * The steer chord is standing help, kept with the prompt options; being queued
 * instead is shown beside the box, since it changes what Send does.
 */
function steerNote(
  canSendNow: boolean,
  otherModel: boolean,
  apple: boolean,
  t: ReturnType<typeof useT>,
): string {
  if (!canSendNow || otherModel) return '';
  return ` · ${t('queue.steerHint', { keys: chordLabel('↵', apple) })}`;
}

function queuedNote(canSendNow: boolean, otherModel: boolean, t: ReturnType<typeof useT>) {
  return canSendNow && otherModel ? t('modelSource.steerQueued') : '';
}

/** The standing note under the follow-up box: what the next message runs with. */
export function runtimeNote(job: AgentJob, t: ReturnType<typeof useT>): string {
  const runtime = connectionAgentName(job.runtime);
  // A chat stopped before it ran saved nothing to restore.
  if (job.state === 'cancelled' && workspaceStarted(job)) {
    return t('composer.runtimeRestores', { runtime });
  }
  return t('composer.runtimeInherits', { runtime });
}

type ComposerView = 'chat' | 'trajectory' | 'context' | 'subagent';

/** Whether the box has the run's status above it, because the view above does not say it. */
function saysStatus(view: ComposerView, oneAgent: boolean): boolean {
  return view === 'context' || (view === 'trajectory' && oneAgent);
}

/**
 * Composer controls and dialogs; request handling remains with the page.
 *
 * The draft's text is read here and nowhere above, so typing draws the
 * composer again and leaves the conversation and the workspace alone. The box
 * itself holds what is typed (`useDraftTextBox`), so no render, whether a
 * streamed frame's or a keystroke's that React refused, can write older text
 * into it.
 */
export function JobComposer({
  job,
  settings,
  runActions,
  draft,
  attachments,
  mcp,
  ssh,
  queue,
  applyGoalObjective,
  composerRef,
  followUpBox,
  questionTurn,
  goalHint,
  setGoalHint,
  selectedSkills,
  setChosenSkills,
  mcpBlockedReason,
  submitting: submission,
  readingFiles,
  setReadingFiles,
  actionError,
  setActionError,
  submitFollowUp,
  steerNow,
  insertGoalCommand,
  onReload,
  todo,
  view,
  oneAgent = false,
  commands,
  run,
  backToBottom,
}: {
  job: AgentJob;
  settings: ReturnType<typeof useJobComposerSettings>;
  runActions: ReturnType<typeof useJobRunActions>;
  draft: ComposerDraftStore;
  attachments: ReturnType<typeof useAttachments>;
  mcp: ReturnType<typeof useThreadComposerMcp>;
  ssh?: ComposerSsh;
  queue: ReturnType<typeof usePendingMessages>;
  /** `/goal <objective>` on this conversation; a refusal is thrown, not drawn. */
  applyGoalObjective: (objective: string) => Promise<void>;
  composerRef: (element: HTMLElement | null) => void;
  followUpBox: MutableRefObject<HTMLTextAreaElement | null>;
  questionTurn: { id: string; attemptId?: number | null; active: boolean };
  goalHint: string | null;
  setGoalHint: (hint: string | null) => void;
  selectedSkills: SelectedSkillApi[];
  setChosenSkills: (skills: SelectedSkillApi[]) => void;
  mcpBlockedReason?: string;
  /** What is being sent: the draft, or Watch PR's own message, which leaves the draft in place. */
  submitting: FollowUpSubmission | null;
  readingFiles: boolean;
  setReadingFiles: (reading: boolean) => void;
  actionError: string | null;
  setActionError: (error: string | null) => void;
  /** Each runs the `/goal` command it is given first: a draft that is one is not sent. */
  submitFollowUp: (
    event: FormEvent<HTMLFormElement>,
    command: GoalCommandControls['submit'],
  ) => void;
  steerNow: (command: GoalCommandControls['submit']) => void;
  insertGoalCommand: () => void;
  onReload?: () => void;
  /** The shown turn's to-dos, whose progress the status line on top of the box gives. */
  todo?: ComposerTodosControl;
  /**
   * What the page shows above it. A subagent's conversation hides it, kept
   * mounted with its draft. Chat's transcript and the Trajectory's list end by
   * saying what the agent is doing; Context says it above the box.
   */
  view: ComposerView;
  /** One subagent is read: the Trajectory lists only its steps, without the run's status. */
  oneAgent?: boolean;
  /** The commands that act on the task (`useJobCommandActions`); this box adds `/model`. */
  commands?: ComposerActions;
  /**
   * Where the run stands (`runState`): said above the box where the view does
   * not (`saysStatus`), and, while it is live, the status line's time counts up.
   */
  run: RunState;
  /** Back to bottom on the top edge, where the turn rail does not show (`ComposerBackToBottom`). */
  backToBottom?: ReactNode;
}) {
  const t = useT();
  const apple = useApplePlatform();
  const threadId = job.threadId;
  const isArchived = Boolean(job.archivedAt);
  const isActive = isActiveJobState(job.state);
  const contextLost = hasLostContext(job);
  // No message box: an archived task offers Unarchive, a lost one a new task.
  const closed = isArchived || contextLost;
  const submitting = submission !== null;
  const {
    config,
    inherited,
    choice,
    inheritedLabel,
    inheritedUnavailable,
    effort,
    effortDropped,
    setChosenEffort,
    modelPicker,
    effortOffer,
  } = settings;
  const { restoring, unarchive } = runActions;
  // Steering puts the draft into the running turn, which answers on its own
  // model, source and reasoning level. A draft that chose another goes as the
  // next turn instead, so it never runs or is billed where its owner did not choose.
  const otherModel =
    Boolean(modelOverride(inherited, choice).model) ||
    'reasoning_effort' in effortOverride(inherited.reasoningEffort, effort);
  // A rewrite in flight, or its questions or result waiting, keeps the prompt
  // options open. Send still sends the draft as it is.
  const [rewriting, setRewriting] = useState(false);
  const canSteer = queue.canSendNow && !otherModel;
  const followUp = useComposerDraftValue(draft);
  const followUpBoxRef = useDraftTextBox(draft, followUpBox);
  useAutoGrow(followUpBox, followUp);
  const composerFrame = useRef<HTMLDivElement>(null);
  const { setValue: setFollowUp } = draft;
  const openContext = useOpenThreadContext();
  const modelCommand = useModelCommand(Boolean(modelPicker));
  const actions: ComposerActions = { ...commands, model: modelCommand.action };
  // A command that cannot act now says why where `/goal` says what it misses.
  const showCommandReason = useCommandReason(actions, goalHint, setGoalHint);
  const goalCommand = useGoalCommand({
    value: followUp,
    setValue: setFollowUp,
    focusComposer: () => followUpBox.current?.focus(),
    onNeedsObjective: () => setGoalHint(t('goal.needsObjective')),
    onApply: applyGoalObjective,
    onError: setActionError,
    // `/context` opens the main Context tab; nothing is sent.
    onContext: openContext,
    actions,
    onUnavailable: showCommandReason,
  });
  const [skillsOpen, setSkillsOpen] = useState(false);
  // The dialogs the + menu opens give focus back to the message box: the menu
  // item that opened them is gone, and on the Trajectory tab the + button may
  // be hidden by the time they close (composerRest.ts).
  const permissions = useMcpPermissionsDialog(job, followUpBox);
  const [dropping, setDropping] = useState(false);
  const options = useComposerOptions(rewriting);
  const rest = useComposerRest({
    view,
    draft: followUp,
    attachments: attachments.entries.length,
    optionsOpen: options.open,
  });
  const box = composerBox(rest.resting);
  const noteId = useId();
  const queued = queuedNote(queue.canSendNow, otherModel, t);
  return (
    <>
      {/* The transcript scrolls under these sticky controls, so they occlude
          it with the page's own surface: the same color as the page, never a
          tint, gradient or blur, so it reads as page rather than a band.
          Their box takes in the column's 16px bottom padding (`-mb-4
          pb-6`), so it ends at the transcript's lower edge both at the end
          and while a reader scrolls back, and the composer does not move
          between the two. */}
      <div
        ref={composerRef}
        data-composer-dock=""
        hidden={view === 'subagent'}
        className="sticky bottom-0 z-10 -mx-1 -mb-4 mt-3 bg-surface px-1 pb-6 pt-2"
      >
        {backToBottom}
        <LiveAgentStatus job={job} run={run} hidden={!saysStatus(view, oneAgent)} />
        {/* `/goal` on its own is not an objective. It is consumed
                    rather than sent to the model, and this is where the owner
                    is told what is missing — beside the box the token is still
                    sitting in. A command that cannot act now says why here. */}
        {goalHint ? (
          <p className="mb-2 text-[12px] text-secondary" role="status">
            {goalHint}
          </p>
        ) : null}
        <NativeQuestionPrompt
          threadId={threadId}
          jobId={questionTurn.id}
          attemptId={questionTurn.attemptId}
          active={questionTurn.active && !isArchived}
        />
        {/* Its own card above the composer rather than inside it: the
                    queue is what the conversation will send next, not part of
                    the message being written. */}
        <PendingMessageQueue
          queue={queue}
          disabled={closed}
          liveTurn={inherited}
          // Over the Trajectory's steps and the Context dashboard it is one
          // line until opened, so it stays clear of what is read above it.
          compact={restingView(view)}
        />
        <SandboxAsleepNote job={job} id={`${noteId}-asleep`} writing={followUp.trim().length > 0} />
        <ComposerStatusLine todo={todo} run={run} attached={!closed} />
        <div
          ref={composerFrame}
          className={
            closed ? undefined : `ui-composer rounded-2xl ${dropping ? 'ui-composer-dropping' : ''}`
          }
          onFocus={rest.onFocus}
          onBlur={rest.onBlur}
        >
          <ComposerMorph resting={rest.resting} frame={composerFrame} />
          <ComposerFrame.Provider value={composerFrame}>
            {job.goal ? (
              <GoalBar
                attached={!closed}
                onCleared={() => followUpBox.current?.focus()}
                threadId={threadId}
                goal={job.goal}
                limits={config?.goal_limits}
                state={{
                  live: hasLiveWork(job),
                  repairing: job.goalTurn?.kind === 'repair' && isActive,
                }}
                onChanged={() => {
                  // The goal belongs to the conversation, so the page's own
                  // reload is what re-reads it. Reimplementing
                  // fetch-and-adapt here would be a second reader of the
                  // same endpoint, and the two would drift.
                  onReload?.();
                }}
              />
            ) : null}
            {isArchived ? (
              <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-gray-200 bg-white p-4 dark:border-white/10 dark:bg-gray-900">
                <div className="min-w-0 flex-1 basis-64">
                  <p className="text-sm font-medium text-gray-900 dark:text-gray-100">
                    {t('sessionArchive.title')}
                  </p>
                  <p className="mt-1 text-xs leading-relaxed text-secondary">
                    {t(
                      contextLost
                        ? 'sessionArchive.contextLost'
                        : isActive
                          ? 'sessionArchive.running'
                          : 'sessionArchive.body',
                    )}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={restoring}
                  onClick={() => void unarchive()}
                  className="rounded-lg bg-gray-900 px-3 py-2 text-xs font-medium text-white transition-colors hover:bg-gray-700 disabled:opacity-50 dark:bg-gray-100 dark:text-gray-900 dark:hover:bg-white"
                >
                  {t(
                    restoring
                      ? 'sessionArchive.restoring'
                      : contextLost
                        ? 'sessionArchive.restore'
                        : 'sessionArchive.continue',
                  )}
                </button>
              </div>
            ) : contextLost ? (
              <ContinueInNewTask job={job} />
            ) : (
              <form
                onSubmit={(event) => void submitFollowUp(event, goalCommand.submit)}
                onDragOver={(event) => {
                  if (submitting || !event.dataTransfer.types.includes('Files')) return;
                  event.preventDefault();
                  setDropping(true);
                }}
                onDragLeave={(event) => {
                  if (event.currentTarget.contains(event.relatedTarget as Node | null)) return;
                  setDropping(false);
                }}
                onDrop={(event) => {
                  event.preventDefault();
                  setDropping(false);
                  if (submitting) return;
                  setReadingFiles(true);
                  void filesFromDataTransfer(event.dataTransfer)
                    .then((dropped) => droppedFiles(dropped, setActionError, t))
                    .then(attachments.add)
                    .catch(() => {
                      // The browser could not list what was dropped: its words
                      // for that are its own, not the reader's.
                      setActionError(t('attach.dropFailed'));
                    })
                    .finally(() => setReadingFiles(false));
                }}
              >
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
                <ComposerTextarea
                  textareaRef={followUpBoxRef}
                  // While empty, Escape here stops the running turn (escapeStopsRun.ts).
                  {...escapeStopsRunMark(attachments.entries.length)}
                  // One line, growing to eight (useAutoGrow.ts), or to 40% of a
                  // short window, and then it scrolls.
                  rows={box.rows}
                  onPaste={(event) => {
                    if (submitting) return;
                    attachments.onPaste(event);
                  }}
                  onChange={(event) => {
                    setFollowUp(event.target.value);
                    if (goalHint) setGoalHint(null);
                  }}
                  // The menu owns the keys while it is showing: Enter
                  // confirms the highlighted command rather than sending
                  // half of one to the model.
                  onKeyDown={(event) => {
                    goalCommand.onKeyDown(event);
                    if (event.defaultPrevented) return;
                    if (canSteer && isSteerChord(event)) {
                      event.preventDefault();
                      void steerNow(goalCommand.submit);
                    }
                  }}
                  // The list is this box's own popup, and the highlighted
                  // row is named to it — the caret never leaves here.
                  // `aria-expanded` is deliberately not used: the textbox
                  // role does not support it, and `aria-controls` pointing
                  // at a list that is only in the DOM while it is open says
                  // the same thing without lying.
                  aria-autocomplete="list"
                  aria-controls={goalCommand.open ? goalCommand.menuId : undefined}
                  aria-activedescendant={goalCommand.activeId}
                  placeholder={t('composer.followUpPlaceholder')}
                  aria-label={t('composer.followUp')}
                  aria-describedby={`${noteId}-asleep ${noteId}-note ${noteId}-queued`}
                  className={`block max-h-[40vh] w-full border-0 bg-transparent px-4 text-sm leading-6 text-foreground placeholder:text-muted focus:outline-none focus:ring-0 ${AUTO_GROW_CLASS} ${box.className}`}
                />
                <FollowUpContextBar
                  draft={followUp}
                  skills={selectedSkills}
                  sentSkills={job.skills}
                  onOpenSkills={() => setSkillsOpen(true)}
                  mcp={mcp}
                  mcpBlocked={mcpBlockedReason !== undefined}
                  ssh={ssh}
                  disabled={submitting}
                  hidden={rest.resting}
                  returnFocus={followUpBox}
                />
                {/* One surface with the box: no rule between them. One row from
                  the `sm` width up, however narrow the column beside the
                  workspace or the inspector: words that repeat a control's
                  name or tooltip give way first (`ui-composer-controls`). */}
                <div
                  hidden={rest.resting}
                  className={`ui-composer-controls ${box.controls} flex-wrap items-end gap-1 px-2.5 pb-2 pt-1 sm:flex-nowrap sm:items-center`}
                >
                  <ComposerPlusMenu
                    onFiles={attachments.add}
                    onOpenSkills={() => setSkillsOpen(true)}
                    skillSummary={String(selectedSkills.length)}
                    goalSummary={t('commands.goalHint')}
                    onOpenGoal={insertGoalCommand}
                    mcp={mcp}
                    ssh={ssh}
                    onOpen={() => {
                      goalCommand.dismiss();
                      mcp.reload();
                    }}
                    mcpBlockedReason={mcpBlockedReason}
                    onMcpPermissions={permissions.open}
                    disabled={submitting}
                  />
                  <ComposerOptionsButton options={options} />
                  <ComposerOptionsPanel options={options}>
                    <PromptRewrite
                      {...settings.rewrite}
                      value={followUp}
                      disabled={submitting}
                      sending={submission === 'draft'}
                      onApply={setFollowUp}
                      onActiveChange={setRewriting}
                      focusDraft={() => followUpBox.current?.focus()}
                    />
                    {/* Standing help for the next message; the box is described by it. */}
                    <p
                      id={`${noteId}-note`}
                      className="px-3 pt-1 text-[12px] leading-4 text-secondary"
                    >
                      {runtimeNote(job, t)}
                      {modelPicker ? '' : ` · ${inheritedLabel}`}
                      {isActive ? ` · ${t('queue.afterThisTurn')}` : ''}
                      {steerNote(queue.canSendNow, otherModel, apple, t)}
                    </p>
                  </ComposerOptionsPanel>
                  <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-1 sm:flex-nowrap">
                    {modelPicker ? (
                      <>
                        {/* The harness stays the thread's; the model is offered
                          again. A model change restarts this member's CLI and
                          native-resumes it in the same retained workspace; it
                          does not replace or clone the sandbox. The model's
                          name is cut short before anything wraps. */}
                        <span className="flex min-w-0">
                          <Picker
                            compact
                            label={t('composer.modelForTurn')}
                            {...modelPicker}
                            triggerRef={modelCommand.triggerRef}
                          />
                        </span>
                        <span className="flex shrink-0">
                          <EffortPicker
                            label={t('composer.reasoningForTurn')}
                            value={effort}
                            offer={effortOffer}
                            connectionId={choice.connectionId}
                            dropped={effortDropped}
                            onChange={setChosenEffort}
                          />
                        </span>
                      </>
                    ) : null}
                    <ComposerMessageActions
                      label={t(isActive ? 'composer.queue' : 'composer.send')}
                      title={t(isActive ? 'composer.queueHint' : 'composer.sendHint')}
                      steerLabel={t('composer.steer')}
                      labelled={isActive}
                      steerTitle={t('composer.steerHint', { keys: chordLabel('Enter', apple) })}
                      onSteer={
                        canSteer && attachments.entries.length === 0
                          ? () => void steerNow(goalCommand.submit)
                          : undefined
                      }
                      disabled={
                        inheritedUnavailable ||
                        !followUp.trim() ||
                        submitting ||
                        attachments.uploading ||
                        readingFiles ||
                        mcp.saving ||
                        Boolean(ssh?.saving) ||
                        goalCommand.busy
                      }
                      busy={submitting || goalCommand.busy}
                    />
                  </div>
                </div>
                <p
                  id={`${noteId}-queued`}
                  hidden={!queued}
                  className="px-4 pb-2.5 text-[12px] leading-4 text-secondary"
                >
                  {queued}
                </p>
                <ModelConnectionNotice config={config} />
                <ErrorText
                  role="status"
                  hidden={!inheritedUnavailable}
                  className="px-4 pb-2.5 text-[12px] leading-4"
                >
                  {t('modelSource.inheritedUnavailable', { label: inheritedLabel })}
                </ErrorText>
              </form>
            )}
          </ComposerFrame.Provider>
        </div>
        {permissions.dialog}
        {skillsOpen ? (
          <Suspense
            fallback={
              <ComposerDialogLoading
                title={t('skills.title')}
                onClose={() => setSkillsOpen(false)}
                returnFocus={followUpBox}
              />
            }
          >
            <SkillSelectionDialog
              limits={config?.skill_limits}
              selected={selectedSkills}
              returnFocus={followUpBox}
              onClose={() => setSkillsOpen(false)}
              onApply={(skills) => {
                const originalIds = new Set(selectedSkills.map((skill) => skill.id));
                if (
                  skills.length !== originalIds.size ||
                  skills.some((skill) => !originalIds.has(skill.id))
                ) {
                  setChosenSkills(skills);
                }
                setSkillsOpen(false);
              }}
            />
          </Suspense>
        ) : null}
        {/* A goal write's refusal is drawn inside the editor that made
                    it, beside the words it refused; this line is the composer's
                    own failures, including a command's. */}
        {actionError ? (
          <ErrorText className="mt-2 text-center text-xs" role="alert">
            {ownerFailureMessage(actionError)}
          </ErrorText>
        ) : null}
      </div>
    </>
  );
}
