'use client';

import { useT } from '@/components/providers';

/** The new task's Run control. Its title names the choice Run is still waiting for. */
export function RunButton({
  disabled,
  starting,
  missing,
  onRun,
}: {
  disabled: boolean;
  starting: boolean;
  missing: 'repository' | 'model' | null;
  onRun: () => void;
}) {
  const t = useT();
  const title = {
    repository: t('composer.chooseRepository'),
    model: t('composer.chooseModel'),
    none: t('composer.runTitle'),
  }[missing ?? 'none'];
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onRun}
      title={title}
      className="ui-button ui-button-primary ml-auto shrink-0 rounded-lg px-3.5 text-[13px]"
    >
      {starting ? t('composer.starting') : t('composer.run')}
      <svg
        aria-hidden="true"
        className="h-3.5 w-3.5"
        fill="none"
        viewBox="0 0 24 24"
        stroke="currentColor"
        strokeWidth={2}
      >
        <path strokeLinecap="round" strokeLinejoin="round" d="M5 12h14m0 0-6-6m6 6-6 6" />
      </svg>
    </button>
  );
}
