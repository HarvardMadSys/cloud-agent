'use client';

import { useModalDialog } from '@/components/ui/useModalDialog';

import { useId, useRef, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { ErrorText } from '@/components/ui/ErrorText';
import { ExitGhost } from '@/lib/exitGhost';
import { AfterLoadingDialog, LoadingDialogExit } from '@/components/ui/dialogMotion';

export const SKILL_FIELD =
  'mt-1 w-full rounded-lg border border-gray-200 dark:border-white/10 bg-transparent px-3 py-2 text-sm text-gray-900 dark:text-gray-100 disabled:opacity-60';
export const SKILL_BUTTON =
  'ui-press inline-flex items-center justify-center gap-1.5 rounded-lg border border-gray-200 dark:border-white/10 bg-white dark:bg-gray-900 px-3 py-2 text-sm font-medium text-gray-700 dark:text-gray-200 enabled:hover:bg-gray-50 dark:enabled:hover:bg-white/5 disabled:cursor-not-allowed disabled:opacity-50';
export const SKILL_PRIMARY =
  'ui-press inline-flex items-center justify-center gap-1.5 rounded-lg bg-gray-900 px-3 py-2 text-sm font-medium text-white enabled:hover:bg-gray-700 dark:bg-gray-100 dark:text-gray-900 dark:enabled:hover:bg-white disabled:cursor-not-allowed disabled:opacity-50';
// A control the owner just pressed is marked aria-disabled while its change is
// sent, not disabled: a browser takes focus from a disabled control. A press
// then does nothing, and it looks as a disabled one would.
export const SKILL_BUSY = 'aria-disabled:cursor-not-allowed aria-disabled:opacity-50';

export function SkillIcon({ className = 'h-4 w-4' }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      aria-hidden="true"
    >
      <path
        strokeLinecap="round"
        strokeLinejoin="round"
        d="M12 5.5C9.5 3.5 6 3 3 4v15c3-1 6.5-.5 9 1.5C14.5 18.5 18 18 21 19V4c-3-1-6.5-.5-9 1.5Zm0 0v15M6 8h3m-3 4h3m6-4h3m-3 4h3"
      />
    </svg>
  );
}

export function SkillSwitch({
  label,
  checked,
  onChange,
  busy = false,
}: {
  label: string;
  checked: boolean;
  onChange: (value: boolean) => void;
  busy?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-label={label}
      aria-checked={checked}
      title={label}
      aria-disabled={busy}
      onClick={() => {
        if (!busy) onChange(!checked);
      }}
      className={`group/switch inline-flex h-5 w-9 shrink-0 items-center rounded-full p-0.5 transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus ${SKILL_BUSY} ${checked ? 'bg-gray-900 dark:bg-gray-100' : 'bg-gray-200 dark:bg-gray-700'}`}
    >
      <span
        aria-hidden="true"
        className={`h-4 w-4 rounded-full bg-white shadow-sm transition-transform duration-snappy ease-spring-snappy group-[:active:not(:disabled):not([aria-disabled=true])]/switch:scale-90 dark:bg-gray-900 ${checked ? 'translate-x-4' : ''}`}
      />
    </button>
  );
}

/** One accessible surface for skill editing, review, and conversation selection. */
export function SkillDialog({
  title,
  description,
  busy = false,
  onClose,
  children,
  footer,
  // Defaulted rather than required: the library screens pass their own English
  // copy today, and a missing label would be worse than an untranslated one.
  dismissLabel = 'Dismiss skill dialog',
  lang = 'en',
  returnFocus,
  standIn = false,
}: {
  title: string;
  description?: string;
  busy?: boolean;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  dismissLabel?: string;
  lang?: string;
  /** Where focus goes when the dialog closes, when its opener is gone by then. */
  returnFocus?: RefObject<HTMLElement>;
  /** Shown while the code of the dialog that takes its place is downloading. */
  standIn?: boolean;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  useModalDialog(panel, { busy, onClose, initialFocus: 'input, textarea', returnFocus });

  if (typeof document === 'undefined') return null;
  return createPortal(
    <div lang={lang} className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label={dismissLabel}
        disabled={busy}
        onClick={onClose}
        className="ui-scrim absolute inset-0 cursor-default bg-gray-900/25 backdrop-blur-[2px] dark:bg-black/50"
      />
      <div
        ref={panel}
        role="dialog"
        lang={lang}
        aria-modal="true"
        aria-labelledby={id}
        className="ui-dialog-panel relative flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-2xl border border-gray-200 bg-white shadow-card dark:border-white/10 dark:bg-gray-900"
      >
        <div className="flex shrink-0 items-start justify-between gap-4 px-6 pt-5 pb-4">
          <div className="min-w-0">
            <h2
              id={id}
              className="break-words text-lg font-semibold text-gray-900 dark:text-gray-100"
            >
              {title}
            </h2>
            {description ? <p className="mt-1 text-sm text-secondary">{description}</p> : null}
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={onClose}
            aria-label="Close skill dialog"
            lang="en"
            className="ui-press shrink-0 rounded-md px-2 py-1 text-sm text-secondary enabled:hover:bg-gray-100 dark:enabled:hover:bg-white/5"
          >
            Close
          </button>
        </div>
        <div className="min-h-0 overflow-y-auto px-6 pb-5">{children}</div>
        {footer ? (
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 border-t border-gray-100 px-6 py-4 dark:border-white/5">
            {footer}
          </div>
        ) : null}
      </div>
      {standIn ? (
        <LoadingDialogExit />
      ) : (
        <>
          <AfterLoadingDialog />
          <ExitGhost />
        </>
      )}
    </div>,
    document.body,
  );
}

export function SkillDefault({
  checked,
  onChange,
  disabled = false,
  busy = false,
}: {
  checked: boolean;
  onChange: (value: boolean) => void;
  disabled?: boolean;
  /** Its own change is being saved: kept focusable, see `SKILL_BUSY`. */
  busy?: boolean;
}) {
  return (
    <label className="mt-5 flex items-start gap-2 text-sm text-gray-700 dark:text-gray-200">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => {
          if (!busy) onChange(event.target.checked);
        }}
        disabled={disabled}
        aria-disabled={busy || undefined}
        className={`mt-1 accent-gray-900 dark:accent-gray-100 ${SKILL_BUSY}`}
      />
      <span>
        Use by default in new tasks
        <span className="mt-0.5 block text-xs text-secondary">
          Choose different skills in each task.
        </span>
      </span>
    </label>
  );
}

export function SkillErrorMessage({ message }: { message: string | null }) {
  return message ? (
    <ErrorText role="alert" className="mt-3 text-sm">
      {message}
    </ErrorText>
  ) : null;
}
