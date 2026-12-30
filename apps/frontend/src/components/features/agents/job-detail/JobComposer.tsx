'use client';

import { useT } from '@/components/providers';
import { useTouchScreen } from '@/lib/touchScreen';
import { usePhone } from '@/lib/phoneScreen';
import { useApplePlatform } from '@/lib/keyboardShortcutPreferences';
import { connectionAgentName } from '@/components/features/agents/models/modelConnectionDisplay';
import type { SelectedSkillApi } from '@/lib/api/skills';
import { chordLabel } from '@/lib/keyboardShortcuts';
import {
  useId,
  useRef,
  useState,
  type FormEvent,
  type MutableRefObject,
  type ReactNode,
} from 'react';
import { ComposerCommandMenu } from '../composer/ComposerCommandMenu';
import { ComposerFrame } from '../composer/composerFrame';
import { ComposerTextarea, type InheritedModel } from '../composer/ConversationComposer';
import { AUTO_GROW_CLASS, useAutoGrow } from '../composer/useAutoGrow';
import { LiveAgentStatus } from '../conversation/LiveAgentStatus';
import { isLiveRunState, type RunState } from '../runState';
import { NativeQuestionPrompt } from '../conversation/NativeQuestionPrompt';
import { PendingMessageQueue } from '../composer/PendingMessageQueue';
import { usePopupPart } from '../composer/popupParts';
import { ownerFailureMessage } from '../adapt/jobState';
import { AttachmentStrip } from '../attachments/AttachmentStrip';
import { useFileDrop } from '../attachments/useFileDrop';
import type { useAttachments } from '../attachments/useAttachments';
import { isSteerChord } from '../composer/composerKeys';
import { escapeStopsRunMark } from '@/components/features/agents/composer/escapeStopsRun';
import { hasLostContext, isActiveJobState, workspaceStarted } from '../conversationJob';
import { modelOverride, type ModelChoice } from '../composer/modelSource';
import { TaskModelConnectionNotice } from '../composer/TaskModelConnectionNotice';
import { GoalBar } from '../goal/GoalBar';
import { takesGoals } from '../goal/takesGoals';
import { hasLiveWork } from '@/components/features/agents/liveWork';
import { useOpenThreadContext } from '../context/threadContextData';
import {
  useGoalCommand,
  type ComposerActions,
  type GoalCommandControls,
} from '@/components/features/agents/composer/useGoalCommand';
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
import {
  ComposerOptionsButton,
  ComposerOptionsPanel,
  useComposerOptions,
} from '@/components/features/agents/composer/ComposerOptions';
import { ComposerStatusLine, type ComposerTodosControl } from './ComposerStatusLine';
import { ComposerMorph } from './ComposerMorph';
import { composerBox, restingView, useComposerRest } from './composerRest';
import { FollowUpContextBar } from './FollowUpContextBar';
import { SkillSelectionDialog } from '../skills/DeferredSkillPicker';
import { ContinueInNewTask, SandboxAsleepNote } from './TaskContinuity';
import type { useJobComposerSettings } from './useJobComposerSettings';
import { useCommandReason, useModelCommand } from './useJobCommandActions';
import { effortOverride } from '@/components/features/agents/models/effort';
import { Button } from '@/components/ui/Button';
import { sameSkills } from '../composer/messageChoices';
import { focusAfterSend, type WaitingSend } from '../composer/useMessageSend';
import { WaitingInBox } from '../composer/WaitingToSend';
import { DeferredPromptRewrite } from '../composer/DeferredPromptRewrite';
import { MessageEnd, MessageStart } from './MessageControls';
import type { FollowUpSubmission } from './runRecovery';
import type { useJobRunActions } from './useJobRunActions';
import { ErrorText } from '@/components/ui/ErrorText';

type Translate = ReturnType<typeof useT>;

function steerNote(byKeys: boolean, apple: boolean, t: Translate): string {
  return byKeys ? ` · ${t('queue.steerHint', { keys: chordLabel('↵', apple) })}` : '';
}

/**
 * Why a draft goes as the next turn instead of into the running one, or `''`. The running turn
 * answers on its own model, source, reasoning level and skills. A draft that chose others is so
 * never billed where its owner did not choose, nor answered without its skills.
 */
export function ownRunNote(
  inherited: InheritedModel,
  { choice, effort }: { choice: ModelChoice; effort: string },
  skills: SelectedSkillApi[],
  t: ReturnType<typeof useT>,
): string {
  if (
    modelOverride(inherited, choice).model ||
    'reasoning_effort' in effortOverride(inherited.reasoningEffort, effort)
  )
    return t('modelSource.steerQueued');
  const chosen = skills.map((skill) => skill.id);
  return sameSkills(chosen, inherited.skillIds ?? []) ? '' : t('queue.steerQueuedSkills');
}

/** What the next message runs with. */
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

/** Whether what the box holds is out, as a message or as a `/goal`. */
const takesDraft = (out: FollowUpSubmission | null) => out === 'draft' || out === 'goal';

/**
 * Composer controls and dialogs; request handling remains with the page. The draft's text is read
 * here and nowhere above, so typing draws only the composer again.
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
  error,
  waiting,
  onError,
  submitFollowUp,
  steerNow,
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
  ssh: ComposerSsh;
  queue: ReturnType<typeof usePendingMessages>;
  applyGoalObjective: (objective: string) => Promise<boolean>;
  composerRef: (element: HTMLElement | null) => void;
  followUpBox: MutableRefObject<HTMLTextAreaElement | null>;
  questionTurn: { id: string; attemptId?: number | null; active: boolean };
  goalHint: string | null;
  setGoalHint: (hint: string | null) => void;
  selectedSkills: SelectedSkillApi[];
  setChosenSkills: (skills: SelectedSkillApi[]) => void;
  mcpBlockedReason?: string;
  /** What is out: the draft, a `/goal`, or a message of the page's own, which leaves the draft. */
  submitting: FollowUpSubmission | null;
  error: string | null;
  /** The message in the box waits for the server to be back. */
  waiting: WaitingSend | null;
  onError: (error: string | null) => void;
  /** Each runs the `/goal` command it is given first: a draft that is one is not sent. */
  submitFollowUp: (
    event: FormEvent<HTMLFormElement>,
    command: GoalCommandControls['submit'],
  ) => void;
  steerNow: (command: GoalCommandControls['submit']) => void;
  onReload?: () => void;
  /** The shown turn's to-dos, for the status line. */
  todo?: ComposerTodosControl;
  /**
   * What the page shows above it. A subagent's conversation hides the composer, kept mounted with
   * its draft.
   */
  view: ComposerView;
  /** The Trajectory lists one subagent's steps, without the run's status. */
  oneAgent?: boolean;
  /** The commands that act on the task (`useJobCommandActions`); this box adds `/model`. */
  commands?: ComposerActions;
  run: RunState;
  /** Back to bottom on the top edge, for a Chat with no room beside it (`ComposerBackToBottom`). */
  backToBottom?: ReactNode;
}) {
  const t = useT();
  const apple = useApplePlatform();
  const touch = useTouchScreen();
  const phone = usePhone();
  const threadId = job.threadId;
  const isArchived = Boolean(job.archivedAt);
  const isActive = isActiveJobState(job.state);
  const contextLost = hasLostContext(job);
  // No message box: an archived task offers Unarchive, a lost one a new task.
  const closed = isArchived || contextLost;
  const submitting = submission !== null;
  const { config, inherited, inheritedLabel, inheritedUnavailable, modelPicker } = settings;
  const { restoring, unarchive } = runActions;
  const ownRun = ownRunNote(inherited, settings, selectedSkills, t);
  // A rewrite in flight, or its questions or result waiting, keeps the prompt options open.
  const [rewriting, setRewriting] = useState(false);
  const canSteer = queue.canSendNow && !ownRun;
  const followUp = useComposerDraftValue(draft);
  const followUpBoxRef = useDraftTextBox(draft, followUpBox);
  useAutoGrow(followUpBox, followUp);
  const composerFrame = useRef<HTMLDivElement>(null);
  const { setValue: setFollowUp } = draft;
  const openContext = useOpenThreadContext();
  const modelCommand = useModelCommand(Boolean(modelPicker));
  const actions: ComposerActions = { ...commands, model: modelCommand.action };
  const showCommandReason = useCommandReason(actions, goalHint, setGoalHint);
  const goals = takesGoals(config, job.runtime);
  const goalCommand = useGoalCommand({
    value: followUp,
    setValue: setFollowUp,
    focusComposer: () => followUpBox.current?.focus(),
    setHint: setGoalHint,
    onApply: applyGoalObjective,
    onError,
    goals,
    onContext: openContext,
    actions,
    onUnavailable: showCommandReason,
  });
  // What a server's chip failed with. Its next press and the + menu take away that, and no other.
  const chipFailure = useRef<string | null>(null);
  const sayOfChip = (words: string | null) => {
    if (words !== null || error === chipFailure.current) onError(words);
    chipFailure.current = words;
  };
  const [skillsOpen, setSkillsOpen] = useState(false);
  usePopupPart(SkillSelectionDialog);
  // The dialogs the + menu opens give focus back to the message box, since the + button may be
  // hidden by the time they close.
  const permissions = useMcpPermissionsDialog(job, followUpBox);
  const drop = useFileDrop({
    disabled: submitting,
    onDrop: (files) => void attachments.addDropped(files, onError),
  });
  const options = useComposerOptions(rewriting);
  const rest = useComposerRest({
    view,
    draft: followUp,
    attachments: attachments.entries.length,
    optionsOpen: options.open,
  });
  const box = composerBox(rest.resting);
  const noteId = useId();
  const queued = queue.canSendNow ? ownRun : '';
  const steer = () => {
    focusAfterSend(followUpBox.current);
    void steerNow(goalCommand.submit);
  };
  return (
    <>
      {/* The transcript scrolls under these sticky controls, so they occlude it with the page's
          own surface and take in the column's bottom padding (`-mb-4 pb-6`), which keeps the
          composer still while a reader scrolls. */}
      <div
        ref={composerRef}
        data-composer-dock=""
        hidden={view === 'subagent'}
        className="sticky bottom-0 z-10 -mx-1 -mb-4 mt-3 bg-surface px-1 pb-[max(0.5rem,calc(1.5rem-var(--ui-safe-bottom)))] pt-2"
      >
        {backToBottom}
        <LiveAgentStatus job={job} run={run} hidden={!saysStatus(view, oneAgent)} />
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
        <PendingMessageQueue
          queue={queue}
          disabled={closed}
          liveTurn={inherited}
          compact={restingView(view)}
        />
        <ComposerStatusLine todo={todo} run={run} attached={!closed} />
        <div
          ref={composerFrame}
          className={
            closed ? undefined : `ui-composer rounded-2xl phone:rounded-[26px] ${drop.className}`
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
                unsupported={!goals}
                state={{ live: hasLiveWork(job) }}
                onChanged={() => {
                  onReload?.();
                }}
              />
            ) : null}
            {isArchived ? (
              <div className="flex flex-wrap items-center justify-between gap-4 ui-card p-4">
                <div className="min-w-0 flex-1 basis-64">
                  <p className="text-sm font-medium text-foreground">{t('sessionArchive.title')}</p>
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
                <Button
                  size="sm"
                  held={restoring}
                  onClick={() => void unarchive()}
                  className="shrink-0"
                >
                  {t(
                    restoring
                      ? 'sessionArchive.restoring'
                      : contextLost
                        ? 'sessionArchive.restore'
                        : 'sessionArchive.continue',
                  )}
                </Button>
              </div>
            ) : contextLost ? (
              <ContinueInNewTask job={job} />
            ) : (
              <form
                className="ui-message-form"
                onSubmit={(event) => {
                  focusAfterSend(followUpBox.current);
                  submitFollowUp(event, goalCommand.submit);
                }}
                {...drop.handlers}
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
                  readOnly={waiting !== null}
                  // While empty, Escape here stops the running turn (escapeStopsRun.ts).
                  {...escapeStopsRunMark(attachments.entries.length)}
                  rows={1}
                  onPaste={(event) => {
                    if (submitting) return;
                    attachments.onPaste(event);
                  }}
                  onChange={(event) => {
                    setFollowUp(event.target.value);
                    if (goalHint) setGoalHint(null);
                  }}
                  // The menu owns the keys while it is showing.
                  onKeyDown={(event) => {
                    goalCommand.onKeyDown(event);
                    if (event.defaultPrevented) return;
                    if (canSteer && isSteerChord(event)) {
                      event.preventDefault();
                      void steerNow(goalCommand.submit);
                    }
                  }}
                  // No `aria-expanded`: the textbox role does not support it.
                  aria-autocomplete="list"
                  aria-controls={goalCommand.open ? goalCommand.menuId : undefined}
                  aria-activedescendant={goalCommand.activeId}
                  placeholder={t(
                    phone ? 'composer.phonePlaceholder' : 'composer.followUpPlaceholder',
                  )}
                  aria-label={t('composer.followUp')}
                  aria-describedby={`${noteId}-asleep ${noteId}-note ${noteId}-queued`}
                  className={`block max-h-[40vh] w-full border-0 bg-transparent px-4 text-sm leading-6 text-foreground placeholder:text-muted focus:outline-none focus:ring-0 phone:max-h-[calc((100dvh-var(--ui-view-top)-var(--ui-view-bottom))*0.4)] phone:px-1 phone:py-2.5 ${AUTO_GROW_CLASS} ${box.className}`}
                />
                <FollowUpContextBar
                  draft={followUp}
                  settings={settings}
                  skills={selectedSkills}
                  sentSkills={job.skills}
                  onOpenSkills={() => setSkillsOpen(true)}
                  // The menu shows why a switch failed. For a chip, the line under the box does.
                  mcp={{ ...mcp, toggle: (server, on) => mcp.toggle(server, on, sayOfChip) }}
                  mcpBlocked={mcpBlockedReason !== undefined}
                  ssh={{ ...ssh, toggle: (id, on) => ssh.toggle(id, on, sayOfChip) }}
                  disabled={submitting}
                  hidden={rest.resting}
                  returnFocus={followUpBox}
                />
                {/* One row from the `sm` width up: words that repeat a control's name give way
                    first (`ui-composer-controls`). */}
                <div
                  hidden={rest.resting}
                  className={`ui-composer-controls ${box.controls} flex-wrap items-end gap-1 px-2.5 pb-2 pt-1 sm:flex-nowrap sm:items-center`}
                >
                  <MessageStart
                    phone={phone}
                    settings={settings}
                    modelRef={modelCommand.triggerRef}
                    onOpenOptions={options.toggle}
                    onFiles={attachments.add}
                    onOpenSkills={() => setSkillsOpen(true)}
                    skillSummary={String(selectedSkills.length)}
                    goalSummary={t('commands.goalHint')}
                    onOpenGoal={goalCommand.insert}
                    mcp={mcp}
                    ssh={ssh}
                    onOpen={() => {
                      goalCommand.dismiss();
                      sayOfChip(null);
                      mcp.reload();
                    }}
                    mcpBlockedReason={mcpBlockedReason}
                    onMcpPermissions={permissions.open}
                    disabled={submitting}
                  />
                  <span className="contents phone:hidden">
                    <ComposerOptionsButton options={options} />
                  </span>
                  <ComposerOptionsPanel options={options}>
                    <DeferredPromptRewrite
                      open={options.open}
                      {...settings.rewrite}
                      value={followUp}
                      disabled={submitting}
                      sending={takesDraft(submission)}
                      onApply={setFollowUp}
                      onActiveChange={setRewriting}
                      focusDraft={() => followUpBox.current?.focus()}
                    />
                    <p
                      id={`${noteId}-note`}
                      className="px-3 pt-1 text-[12px] leading-4 text-secondary"
                    >
                      {runtimeNote(job, t)}
                      {modelPicker ? '' : ` · ${inheritedLabel}`}
                      {isActive ? ` · ${t('queue.afterThisTurn')}` : ''}
                      {steerNote(canSteer && !touch, apple, t)}
                    </p>
                  </ComposerOptionsPanel>
                  <MessageEnd
                    phone={phone}
                    touch={touch}
                    active={isActive}
                    drafted={followUp.trim() !== ''}
                    blocked={
                      inheritedUnavailable ||
                      submitting ||
                      attachments.uploading ||
                      mcp.saving ||
                      ssh.saving ||
                      goalCommand.busy
                    }
                    busy={submitting || goalCommand.busy}
                    settings={settings}
                    modelRef={modelCommand.triggerRef}
                    stop={{ live: isLiveRunState(run), ...runActions }}
                    onSteer={canSteer && attachments.entries.length === 0 ? steer : undefined}
                  />
                </div>
                <p
                  id={`${noteId}-queued`}
                  hidden={!queued}
                  className="px-4 pb-2.5 text-[12px] leading-4 text-secondary"
                >
                  {queued}
                </p>
                <TaskModelConnectionNotice config={config} />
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
        <SandboxAsleepNote job={job} id={`${noteId}-asleep`} writing={followUp.trim().length > 0} />
        {permissions.dialog}
        {skillsOpen ? (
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
        ) : null}
        <WaitingInBox waiting={waiting} className="justify-center" />
        {error ? (
          <ErrorText className="mt-2 text-center text-xs" role="alert">
            {ownerFailureMessage(error)}
          </ErrorText>
        ) : null}
      </div>
    </>
  );
}
