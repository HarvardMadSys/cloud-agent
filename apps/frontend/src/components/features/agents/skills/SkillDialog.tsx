'use client';

import { useT } from '@/components/providers';
import { DialogFrame, type DialogFrameProps } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';

export const SKILL_BUTTON = 'ui-button ui-button-secondary';
export const SKILL_PRIMARY = 'ui-button ui-button-primary';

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

/** A dialog of the skill library. */
export function SkillDialog(props: Omit<DialogFrameProps, 'closeLabel' | 'initialFocus'>) {
  const t = useT();
  return <DialogFrame {...props} closeLabel={t('skills.dismiss')} initialFocus="input, textarea" />;
}

export function SkillErrorMessage({ message }: { message: string | null }) {
  return message ? (
    <ErrorText role="alert" className="mt-3 text-sm">
      {message}
    </ErrorText>
  ) : null;
}
