'use client';

import { useT } from '@/components/providers';

/**
 * The new task's Run control, filled only while the task can run. Its title
 * names the choice Run is still waiting for. The mark after its word is the
 * Return key, which runs the task from the box.
 */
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
      // Flat: the accent alone says it is ready, and the hover's quiet grey
      // that it is not. No ring, light or shadow beside the box's own.
      className="ui-button ml-auto h-9 shrink-0 gap-2 rounded-md bg-accent py-0 pl-3.5 pr-2.5 text-[13.5px] text-accent-foreground enabled:hover:bg-accent-hover disabled:cursor-default disabled:bg-surface-hover disabled:text-muted disabled:opacity-100"
    >
      {starting ? t('composer.starting') : t('composer.run')}
      <svg
        aria-hidden="true"
        className="h-3.5 w-3.5"
        fill="none"
        viewBox="0 0 14 14"
        stroke="currentColor"
        strokeWidth={1.4}
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M11 3v3.5a2 2 0 0 1-2 2H3.5M6 6 3.5 8.5 6 11" />
      </svg>
    </button>
  );
}
