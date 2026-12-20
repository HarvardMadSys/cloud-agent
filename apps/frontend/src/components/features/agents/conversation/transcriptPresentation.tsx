'use client';

import { useCallback, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import {
  MENU_ACTIONS,
  MENU_DIVIDER,
  MENU_HEADING,
  MENU_POSITIONED,
  MENU_ROW_SELECTED_START,
  MENU_ROW_START,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';

export type TranscriptPresentation = 'compact' | 'standard' | 'detailed';

/** What a task shows, and whether that is the account's default or the task's own. */
export interface TranscriptPresentationState {
  /** The level this task shows. */
  mode: TranscriptPresentation;
  /** The level of every task of the account that has none of its own. */
  defaultMode: TranscriptPresentation;
  /** This task keeps its own level and ignores the default. */
  taskOnly: boolean;
}

/** Choosing a level, or making the shown level this task's own. */
export type TranscriptPresentationChange = { mode: TranscriptPresentation } | { taskOnly: boolean };

const INITIAL: TranscriptPresentationState = {
  mode: 'standard',
  defaultMode: 'standard',
  taskOnly: false,
};

export const transcriptPresentationDefaultKey = (userId: string) =>
  `agents.transcript.presentation.default:${encodeURIComponent(userId)}`;

export const transcriptPresentationTaskKey = (userId: string, threadId: string) =>
  `agents.transcript.presentation.task:${encodeURIComponent(userId)}:${encodeURIComponent(threadId)}`;

/**
 * A level chosen in a task without its own becomes the default for every such
 * task; in a task with its own, it changes only that task. Clearing a task's
 * own level returns it to the default.
 */
export function nextPresentation(
  state: TranscriptPresentationState,
  change: TranscriptPresentationChange,
): TranscriptPresentationState {
  if ('taskOnly' in change) {
    return change.taskOnly
      ? { ...state, taskOnly: true }
      : { mode: state.defaultMode, defaultMode: state.defaultMode, taskOnly: false };
  }
  return state.taskOnly
    ? { ...state, mode: change.mode }
    : { mode: change.mode, defaultMode: change.mode, taskOnly: false };
}

/** Whether a change alters what the task shows, rather than only where it is kept. */
export const changesMode = (
  state: TranscriptPresentationState,
  change: TranscriptPresentationChange,
) => nextPresentation(state, change).mode !== state.mode;

function parsePresentation(value: string | null): TranscriptPresentation | null {
  return value === 'compact' || value === 'standard' || value === 'detailed' ? value : null;
}

function readStored(key: string): TranscriptPresentation | null {
  try {
    return parsePresentation(localStorage.getItem(key));
  } catch {
    // Storage is optional; the current conversation remains usable.
    return null;
  }
}

function writeStored(key: string, mode: TranscriptPresentation | null) {
  try {
    if (mode === null) localStorage.removeItem(key);
    else localStorage.setItem(key, mode);
  } catch {
    // A blocked write must not block the user's display choice.
  }
}

/**
 * The default chosen in this page's life, by default key. It stands in when
 * storage is blocked, so a level chosen in one task still reaches the next.
 */
const rememberedDefaults = new Map<string, TranscriptPresentation>();

/** Forgets the defaults kept in memory; tests call this between cases. */
export const forgetRememberedDefaults = () => rememberedDefaults.clear();

function readState(defaultKey: string | null, taskKey: string | null) {
  const defaultMode =
    (defaultKey ? (readStored(defaultKey) ?? rememberedDefaults.get(defaultKey)) : null) ??
    'standard';
  const own = taskKey ? readStored(taskKey) : null;
  return { mode: own ?? defaultMode, defaultMode, taskOnly: own !== null };
}

const ownMode = (state: TranscriptPresentationState) => (state.taskOnly ? state.mode : null);

/**
 * The level an account shows in every task, unless a task keeps its own. A
 * task's own level covers the whole conversation, including all its turns.
 */
export function useTranscriptPresentation(userId: string | undefined, threadId: string) {
  const defaultKey = userId ? transcriptPresentationDefaultKey(userId) : null;
  const taskKey = userId ? transcriptPresentationTaskKey(userId, threadId) : null;
  const owner = useRef(taskKey);
  owner.current = taskKey;
  const [saved, setSaved] = useState<{ key: string | null; state: TranscriptPresentationState }>({
    key: null,
    state: INITIAL,
  });
  const current = saved.key === taskKey ? saved.state : INITIAL;
  const latest = useRef(current);
  latest.current = current;

  useLayoutEffect(() => {
    // Before the first paint, so the task never shows Standard and then the stored level.
    const read = () => setSaved({ key: taskKey, state: readState(defaultKey, taskKey) });
    read();
    const onStorage = (event: StorageEvent) => {
      if (owner.current !== taskKey || !taskKey) return;
      if (event.key === null || event.key === defaultKey || event.key === taskKey) read();
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, [defaultKey, taskKey]);

  const update = useCallback(
    (change: TranscriptPresentationChange) => {
      if (owner.current !== taskKey) return;
      const before = latest.current;
      const after = nextPresentation(before, change);
      if (defaultKey && after.defaultMode !== before.defaultMode) {
        rememberedDefaults.set(defaultKey, after.defaultMode);
        writeStored(defaultKey, after.defaultMode);
      }
      if (taskKey && ownMode(after) !== ownMode(before)) writeStored(taskKey, ownMode(after));
      latest.current = after;
      setSaved({ key: taskKey, state: after });
    },
    [defaultKey, taskKey],
  );

  return [current, update] as const;
}

/** Keeps the shown level for this task only; the line under it says which rule applies. */
function TaskOnlyItem({
  id,
  value,
  onChange,
}: {
  id: string;
  value: TranscriptPresentationState;
  onChange: (change: TranscriptPresentationChange) => void;
}) {
  const t = useT();
  const description = value.taskOnly
    ? t('transcript.taskOnlyOnDescription', { mode: t(`transcript.${value.defaultMode}`) })
    : t('transcript.taskOnlyOffDescription');
  return (
    <button
      type="button"
      role="menuitemcheckbox"
      aria-checked={value.taskOnly}
      aria-labelledby={`${id}-task-label`}
      aria-describedby={`${id}-task-description`}
      tabIndex={-1}
      // The menu stays open, so a level can be chosen for this task next.
      onClick={() => onChange({ taskOnly: !value.taskOnly })}
      className={MENU_ROW_START}
    >
      <span aria-hidden="true" className="flex w-4 shrink-0 pt-[3px]">
        <span
          className={`flex h-3.5 w-3.5 items-center justify-center rounded-[3px] border ${
            value.taskOnly
              ? 'border-accent bg-accent text-accent-foreground'
              : 'border-border-strong bg-surface'
          }`}
        >
          {value.taskOnly ? (
            <svg className="h-2.5 w-2.5" viewBox="0 0 12 12" fill="none" stroke="currentColor">
              <path d="m2.5 6.5 2.5 2.5 4.5-5" strokeWidth={2} strokeLinecap="round" />
            </svg>
          ) : null}
        </span>
      </span>
      <span className="min-w-0">
        <span id={`${id}-task-label`} className="block text-sm">
          {t('transcript.taskOnly')}
        </span>
        <span id={`${id}-task-description`} className="mt-0.5 block text-xs text-muted">
          {description}
        </span>
      </span>
    </button>
  );
}

export function TranscriptPresentationControl({
  value,
  onChange,
}: {
  value: TranscriptPresentationState;
  onChange: (change: TranscriptPresentationChange) => void;
}) {
  const t = useT();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const label = t('transcript.display', { mode: t(`transcript.${value.mode}`) });
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: {
      gap: 8,
      width: 288,
      maxWidth: 320,
      preferredHeight: 300,
      maxHeight: 400,
    },
    initialFocus: 'selected',
  });

  return (
    <>
      <button
        ref={trigger}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={popup.triggerKeyDown}
        title={label}
        className="ui-focus-ring inline-flex min-h-9 items-center gap-1.5 rounded-md px-2 py-1 text-xs text-muted transition-colors hover:bg-surface-hover hover:text-foreground aria-expanded:bg-surface-muted aria-expanded:text-foreground [@media(pointer:coarse)]:min-h-11"
      >
        <svg
          aria-hidden="true"
          className="h-3.5 w-3.5 shrink-0"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.8}
        >
          <path d="M3 6h7m4 0h7M3 12h12m4 0h2M3 18h3m4 0h11" />
          <circle cx="12" cy="6" r="2" />
          <circle cx="17" cy="12" r="2" />
          <circle cx="8" cy="18" r="2" />
        </svg>
        {/* In a narrow header the label pushed the run controls onto another
            row; the icon stays, and the label remains the button's name
            (`.agent-conversation-label`, globals.css). */}
        <span className="agent-conversation-label">{label}</span>
        <svg
          aria-hidden="true"
          className="h-3 w-3 shrink-0"
          viewBox="0 0 20 20"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.6}
        >
          <path d="m5 7.5 5 5 5-5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open &&
        createPortal(
          <div
            id={id}
            ref={menu}
            role="menu"
            aria-labelledby={`${id}-title`}
            aria-describedby={`${id}-hint`}
            style={popup.style}
            className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-72 max-w-[calc(100vw-1rem)]`}
            onKeyDown={popup.onKeyDown}
          >
            <div id={`${id}-title`} className={MENU_HEADING}>
              {t('transcript.displayTitle')}
            </div>
            {(['compact', 'standard', 'detailed'] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                role="menuitemradio"
                aria-checked={value.mode === mode}
                aria-labelledby={`${id}-${mode}-label`}
                aria-describedby={`${id}-${mode}-description`}
                tabIndex={-1}
                onClick={() => {
                  onChange({ mode });
                  setOpen(false);
                  trigger.current?.focus();
                }}
                className={value.mode === mode ? MENU_ROW_SELECTED_START : MENU_ROW_START}
              >
                <span aria-hidden="true" className="w-4 shrink-0 text-sm">
                  {value.mode === mode ? '✓' : ''}
                </span>
                <span className="min-w-0">
                  <span id={`${id}-${mode}-label`} className="block text-sm">
                    {t(`transcript.${mode}`)}
                  </span>
                  <span
                    id={`${id}-${mode}-description`}
                    className="mt-0.5 block text-xs text-muted"
                  >
                    {t(`transcript.${mode}Description`)}
                  </span>
                </span>
              </button>
            ))}
            <div role="separator" className={MENU_DIVIDER} />
            <TaskOnlyItem id={id} value={value} onChange={onChange} />
            <div
              id={`${id}-hint`}
              className="mt-1.5 border-t border-border px-2.5 pb-2 pt-2.5 text-xs text-muted"
            >
              {t('transcript.displayHint')}
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
