'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { clearAgentGoal, pauseAgentGoal, resumeAgentGoal } from '@/lib/api/agents';
import type { AgentGoal } from '../types';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/dictionaries/en';
import { say, type Message } from '@/lib/i18n/translate';
import { GoalIcon } from './GoalIcon';
import { writeGoal } from './goalApi';
import { useGoalWrite } from './useGoalWrite';
import { GoalActionsMenu } from './GoalActionsMenu';
import type { GoalLimitsApi, GoalPauseReason } from '@/lib/api/agents';
import { hasPrimaryModifier } from '@/lib/keyboardShortcuts';
import { ErrorText } from '@/components/ui/ErrorText';

const BUTTON =
  'inline-flex min-h-8 items-center rounded-lg px-3 py-1.5 text-xs focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus disabled:cursor-not-allowed disabled:opacity-40 [@media(pointer:coarse)]:min-h-11';
const PLAIN_BUTTON = `${BUTTON} text-gray-600 hover:bg-gray-200/60 dark:text-gray-300 dark:hover:bg-white/10`;

interface GoalBandState {
  live: boolean;
  repairing: boolean;
}

export function GoalBar({
  threadId,
  goal,
  limits,
  state,
  onChanged,
  onCleared,
  attached = false,
}: {
  threadId: string;
  goal: AgentGoal;
  /** Until /config answers, only the server bounds the objective. */
  limits?: GoalLimitsApi;
  state: GoalBandState;
  onChanged: () => void;
  onCleared?: () => void;
  attached?: boolean;
}) {
  const t = useT();
  const [editing, setEditing] = useState(false);
  const [confirmingClear, setConfirmingClear] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const clearPrompt = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  const { busy, error, run, clearError } = useGoalWrite(onChanged);

  useEffect(() => {
    if (wasEditing.current && !editing) trigger.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  const rounds = roundsText(t, goal);
  const paused = goal.state === 'paused';
  const complete = goal.state === 'complete';
  const needsInput = paused && goal.pauseReason === 'needs_input';
  const waiting = goal.state === 'active' && !state.live;
  const spent = goal.maxRounds !== null && goal.roundsUsed >= goal.maxRounds;
  const activeStatus = state.repairing
    ? 'goal.activeRepairing'
    : waiting
      ? 'goal.activeWaiting'
      : 'goal.active';
  const status = complete
    ? t('goal.complete')
    : paused
      ? t(needsInput ? 'goal.needsInput' : 'goal.paused')
      : t(activeStatus);
  const reason = paused
    ? [t(pauseKey(goal.pauseReason)), goal.pauseDetail].filter(Boolean).join(' · ')
    : complete && goal.completionBasis === 'model_reported'
      ? t('goal.completeReported')
      : null;
  const resumeHint = spent ? t('goal.limitResumeLiftsHint') : t('goal.resumeHint');
  const cancelClear = () => {
    setConfirmingClear(false);
    trigger.current?.focus();
  };

  return (
    <section
      aria-label={t('goal.region')}
      className={`bg-gray-50/80 px-3 py-2 text-gray-600 dark:bg-gray-950/40 dark:text-gray-300 ${
        attached
          ? 'rounded-t-2xl border-b border-gray-200/80 dark:border-white/10'
          : 'mb-2 rounded-xl border border-gray-200 dark:border-white/10'
      }`}
    >
      <div className="flex items-start gap-2.5">
        <GoalIcon className="mt-1 h-4 w-4 shrink-0 text-crimson dark:text-crimson-light" />
        <div className="min-w-0 flex-1">
          {!editing ? (
            <button
              type="button"
              onClick={() => setExpanded((value) => !value)}
              aria-expanded={expanded}
              title={goal.objective}
              className={`block w-full min-w-0 rounded py-0.5 text-left text-sm font-medium text-gray-900 focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus dark:text-gray-100 ${
                expanded ? 'whitespace-pre-wrap break-words' : 'truncate'
              }`}
            >
              {goal.objective}
            </button>
          ) : null}
          <div role="status" aria-label={t('attach.goal')}>
            <div
              className={`flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs ${editing ? 'pt-1' : 'mt-1.5'}`}
            >
              <span
                className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 ${
                  paused
                    ? 'bg-amber-50 text-amber-800 dark:bg-amber-400/10 dark:text-amber-200'
                    : waiting
                      ? 'bg-gray-100 text-gray-600 dark:bg-white/5 dark:text-gray-300'
                      : 'bg-emerald-50 text-emerald-800 dark:bg-emerald-400/10 dark:text-emerald-200'
                }`}
              >
                <StatusIcon
                  kind={complete ? 'complete' : paused ? 'paused' : waiting ? 'waiting' : 'active'}
                />
                {status}
              </span>
              <span className="text-gray-500 dark:text-gray-400">{rounds}</span>
            </div>
            {reason ? (
              <p className="mt-2 break-words text-xs leading-relaxed text-gray-600 dark:text-gray-400">
                {reason}
              </p>
            ) : null}
            {paused && spent ? (
              <p className="mt-2 text-xs leading-relaxed text-gray-600 dark:text-gray-400">
                {t('goal.limitResumeLifts', { max: goal.maxRounds ?? 0 })}
              </p>
            ) : null}
            {paused && state.live ? (
              <p className="mt-2 text-xs leading-relaxed text-gray-600 dark:text-gray-400">
                {t('goal.pausedRunning')}
              </p>
            ) : null}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          {!complete && !editing ? (
            <GoalAction
              disabled={busy}
              tone={paused ? 'primary' : 'plain'}
              label={t(paused ? 'goal.resume' : 'goal.pause')}
              hint={paused ? resumeHint : t('goal.pauseHint')}
              onClick={() =>
                void run(() => (paused ? resumeAgentGoal(threadId) : pauseAgentGoal(threadId)))
              }
            >
              {paused ? <ResumeIcon /> : <PauseIcon />}
            </GoalAction>
          ) : null}
          <GoalActionsMenu
            triggerRef={trigger}
            canEdit={!complete}
            disabled={busy || editing}
            onEdit={() => {
              clearError();
              setConfirmingClear(false);
              setEditing(true);
            }}
            onClear={() => {
              clearError();
              setConfirmingClear(true);
            }}
          />
        </div>
      </div>
      {confirmingClear ? (
        // Escape belongs to the question here: unhandled, it would reach the page's Stop.
        <div
          role="group"
          aria-labelledby={clearPrompt}
          onKeyDown={(event) => {
            if (event.key !== 'Escape' || event.nativeEvent.isComposing) return;
            event.preventDefault();
            event.stopPropagation();
            if (!busy) cancelClear();
          }}
          className="mt-2 flex flex-wrap items-center justify-end gap-2 sm:ml-[26px]"
        >
          <p
            id={clearPrompt}
            className="mr-auto text-xs leading-relaxed text-gray-600 dark:text-gray-300"
          >
            {t('goal.clearConfirm')}
          </p>
          <button
            type="button"
            autoFocus
            disabled={busy}
            onClick={cancelClear}
            className={PLAIN_BUTTON}
          >
            {t('goal.editCancel')}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              // A goal changed from another tab since is refused, not cleared.
              void run(() => clearAgentGoal(threadId, goal.revision)).then((landed) => {
                setConfirmingClear(false);
                if (landed) onCleared?.();
                else trigger.current?.focus();
              });
            }}
            className={`${BUTTON} bg-status-error font-medium text-white hover:bg-status-error/90`}
          >
            {t('goal.clear')}
          </button>
        </div>
      ) : null}
      {editing ? (
        <div className="mt-3 sm:ml-[26px]">
          <GoalEditor
            initial={goal.objective}
            limits={limits}
            busy={busy}
            error={error}
            onCancel={() => {
              clearError();
              setEditing(false);
            }}
            onSave={(objective) => {
              void run(() => writeGoal(threadId, objective, goal.revision)).then((landed) => {
                if (landed) setEditing(false);
              });
            }}
          />
        </div>
      ) : null}
      {error && !editing ? (
        <ErrorText role="alert" className="mt-2 text-xs">
          {say(t, error)}
        </ErrorText>
      ) : null}
    </section>
  );
}

/**
 * Mounted only while editing. The draft is seeded once, so a refused write that re-reads the goal
 * never puts another tab's words in the box.
 */
function GoalEditor({
  initial,
  limits,
  busy,
  error,
  onSave,
  onCancel,
}: {
  initial: string;
  limits: GoalLimitsApi | undefined;
  busy: boolean;
  error: Message | null;
  onSave: (objective: string) => void;
  onCancel: () => void;
}) {
  const t = useT();
  const fieldId = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const [draft, setDraft] = useState(initial);

  useEffect(() => {
    const control = field.current;
    if (!control) return;
    control.focus();
    control.setSelectionRange(control.value.length, control.value.length);
  }, []);

  const trimmed = draft.trim();
  const maxChars = limits?.max_objective_chars;
  const tooLong = maxChars !== undefined && draft.length > maxChars;
  const canSave = trimmed.length > 0 && !tooLong && !busy;

  return (
    <div
      className="w-full"
      onKeyDown={(event) => {
        if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          if (!busy) onCancel();
        }
      }}
    >
      <label htmlFor={fieldId} className="mb-1.5 block text-xs text-secondary">
        {t('goal.objective')}
      </label>
      <textarea
        id={fieldId}
        ref={field}
        rows={2}
        value={draft}
        readOnly={busy}
        maxLength={maxChars}
        aria-invalid={tooLong || undefined}
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          // An IME's Escape cancels the candidate it is showing, not the edit.
          if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
          // The objective may run to several lines, so Enter is a newline and Cmd/Ctrl+Enter
          // saves.
          if (event.key === 'Enter' && hasPrimaryModifier(event)) {
            event.preventDefault();
            if (canSave) onSave(trimmed);
          }
        }}
        className="block w-full resize-y rounded-lg border border-gray-200 bg-white px-3 py-2.5 text-base leading-relaxed text-gray-900 focus:border-focus focus:outline-none focus:ring-1 focus:ring-focus dark:border-white/10 dark:bg-gray-900 dark:text-gray-100 sm:text-sm"
      />
      <div className="mt-2 flex flex-wrap items-center justify-end gap-2">
        <button type="button" disabled={busy} onClick={onCancel} className={PLAIN_BUTTON}>
          {t('goal.editCancel')}
        </button>
        <button
          type="button"
          disabled={!canSave}
          onClick={() => onSave(trimmed)}
          className={`${BUTTON} bg-crimson font-medium text-white hover:bg-crimson-dark`}
        >
          {busy ? t('goal.editSaving') : t('goal.editSave')}
        </button>
        {tooLong ? (
          <ErrorText as="span" role="alert" className="w-full text-xs">
            {t('goal.objectiveTooLong', { max: maxChars })}
          </ErrorText>
        ) : null}
        {error ? (
          <ErrorText as="span" role="alert" className="w-full text-xs">
            {say(t, error)}
          </ErrorText>
        ) : null}
      </div>
    </div>
  );
}

function roundsText(
  t: ReturnType<typeof useT>,
  goal: Pick<AgentGoal, 'roundsUsed' | 'maxRounds'>,
): string {
  if (goal.maxRounds === null) {
    return goal.roundsUsed === 1
      ? t('goal.roundsRunOne')
      : t('goal.roundsRun', { used: goal.roundsUsed });
  }
  return t('goal.roundsBounded', { used: goal.roundsUsed, max: goal.maxRounds });
}

function GoalAction({
  children,
  onClick,
  disabled,
  label,
  hint,
  tone = 'plain',
}: {
  children: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
  label: string;
  hint: string;
  tone?: 'plain' | 'primary';
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={hint}
      className={`inline-flex min-h-8 shrink-0 items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-xs transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-focus disabled:cursor-not-allowed disabled:opacity-40 [@media(pointer:coarse)]:min-h-11 [@media(pointer:coarse)]:min-w-11 ${
        tone === 'primary'
          ? 'bg-crimson text-white hover:bg-crimson-dark'
          : 'text-secondary hover:bg-gray-200/60 hover:text-foreground dark:hover:bg-white/10'
      }`}
    >
      {children}
      <span className="hidden sm:inline">{label}</span>
    </button>
  );
}

const ICON = 'h-3.5 w-3.5';

function PauseIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      aria-hidden="true"
      className={ICON}
    >
      <path strokeLinecap="round" d="M9.5 5v14M14.5 5v14" />
    </svg>
  );
}

function ResumeIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      aria-hidden="true"
      className={ICON}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="M7.5 5.2 19 12 7.5 18.8V5.2Z" />
    </svg>
  );
}

function StatusIcon({ kind }: { kind: 'active' | 'waiting' | 'paused' | 'complete' }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      className="h-3 w-3 shrink-0"
    >
      {kind === 'complete' ? (
        <path strokeLinecap="round" strokeLinejoin="round" d="m5 12 4 4L19 6" />
      ) : kind === 'paused' ? (
        <path strokeLinecap="round" d="M9 5v14M15 5v14" />
      ) : kind === 'waiting' ? (
        <>
          <circle cx="12" cy="12" r="8" />
          <path strokeLinecap="round" d="M12 7v5l3 2" />
        </>
      ) : (
        <path strokeLinecap="round" strokeLinejoin="round" d="M3 12h4l3-7 4 14 3-7h4" />
      )}
    </svg>
  );
}

const PAUSE_KEYS: Record<GoalPauseReason, TranslationKey> = {
  user: 'goal.pauseUser',
  fork: 'goal.pausedFork',
  needs_input: 'goal.pauseNeedsInput',
  round_limit: 'goal.pauseRoundLimit',
  execution_failed: 'goal.pauseExecutionFailed',
  cancelled: 'goal.pauseCancelled',
  report_invalid: 'goal.pauseReportInvalid',
  report_unavailable: 'goal.pauseReportUnavailable',
  runtime_unsupported: 'goal.pauseRuntimeUnsupported',
  context_lost: 'goal.pauseContextLost',
  access_denied: 'goal.pauseAccessDenied',
  quota_unavailable: 'goal.pauseQuotaUnavailable',
  scheduling_failed: 'goal.pauseSchedulingFailed',
  archived: 'goal.pauseArchived',
};

/** An unrecognised reason is still a reason: say it stopped, not what it was. */
function pauseKey(reason: GoalPauseReason | undefined): TranslationKey {
  // Own entries only: a reason named `constructor` must not find Object.prototype's.
  return reason && Object.hasOwn(PAUSE_KEYS, reason) ? PAUSE_KEYS[reason] : 'goal.pauseUnknown';
}
