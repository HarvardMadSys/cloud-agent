'use client';

import { DialogFrame, type DialogFrameProps } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';

export const SKILL_FIELD =
  'mt-1 w-full rounded-lg border border-gray-200 dark:border-white/10 bg-transparent px-3 py-2 text-sm text-gray-900 dark:text-gray-100 disabled:opacity-60';
export const SKILL_BUTTON = 'ui-button ui-button-secondary';
export const SKILL_PRIMARY = 'ui-button ui-button-primary';
// For a control the owner just pressed: aria-disabled while its change is sent, not disabled, so it
// keeps focus.
export const SKILL_BUSY = 'aria-disabled:cursor-not-allowed aria-disabled:opacity-50';

export function SkillIcon({ className }: { className: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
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

/** A dialog of the skill library, whose screens are in English only. */
export function SkillDialog(props: Omit<DialogFrameProps, 'closeLabel' | 'initialFocus'>) {
  return (
    <DialogFrame
      {...props}
      closeLabel="Close skill dialog"
      initialFocus="input, textarea"
      lang="en"
    />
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
  /** Its own change is being saved: see `SKILL_BUSY`. */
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
        className={`mt-0.5 ${SKILL_BUSY}`}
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
