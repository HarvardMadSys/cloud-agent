'use client';

import { useT } from '@/components/providers';

// The new-task box's own looks, which the composer and the frame the server draws for it
// (`NewTaskOpening`) share, so that a page changes nothing but the controls as it comes to life.

/** The box: a prompt over a row of controls. `still` when it is on the page already. */
export function taskBoxClass(still: boolean): string {
  return `ui-composer ui-composer-hero ${still ? '' : 'ui-welcome-enter-box'}`;
}

/** The prompt, three lines tall at rest. */
export const TASK_PROMPT =
  'block min-h-24 w-full rounded-t-[15px] border-0 bg-transparent px-5 pb-1.5 pt-[18px] text-base leading-6 tracking-[-0.006em] text-foreground placeholder:text-muted focus:outline-none focus:ring-0 disabled:cursor-not-allowed';

const CONTROL =
  'h-9 rounded-md bg-surface-hover bg-clip-content p-1 motion-safe:animate-pulse [@media(pointer:coarse)]:h-11';

const ICON = 'w-9 [@media(pointer:coarse)]:w-11';

/**
 * The controls' row until the choices they offer have loaded. Each outline is as wide as what a
 * first visit puts in its place, so a narrow box takes its second row from the start.
 */
export function TaskControlsOutline() {
  const t = useT();
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-0.5">
      <span role="status" className="sr-only">
        {t('common.loading')}
      </span>
      <span aria-hidden="true" className={`${CONTROL} ${ICON}`} />
      <span aria-hidden="true" className={`${CONTROL} ${ICON}`} />
      <span aria-hidden="true" className={`${CONTROL} w-36`} />
      <span aria-hidden="true" className={`${CONTROL} w-40`} />
      <span aria-hidden="true" className={`${CONTROL} ml-auto w-[72px]`} />
    </div>
  );
}
