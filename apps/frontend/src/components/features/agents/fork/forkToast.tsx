'use client';

import toast from 'react-hot-toast';
import type { Translator } from '@/lib/i18n/translate';
import { TaskLink, type TaskTarget } from '../taskMove';

/** Say that a fork is being created, until `showForkReady` or `toast.dismiss` replaces it. */
export function showForkProgress(t: Translator): string {
  return toast.loading(t('fork.creating'));
}

/** The link is for an owner who has left the page that would open the fork itself. */
export function showForkReady(progress: string, fork: TaskTarget, t: Translator): void {
  toast.success(
    (shown) => (
      <span className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span>{t('fork.ready')}</span>
        <TaskLink
          to={fork}
          onClick={() => toast.dismiss(shown.id)}
          className="ui-focus-ring rounded-sm ui-link"
        >
          {t('fork.open')}
        </TaskLink>
      </span>
    ),
    { id: progress, duration: 8000 },
  );
}
