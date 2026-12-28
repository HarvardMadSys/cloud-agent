'use client';

import toast from 'react-hot-toast';
import type { Translator } from '@/lib/i18n/translate';
import { TaskLink, type TaskTarget } from '../taskMove';
import type { ForkKind } from './forkKinds';

/** Say that a fork is being created, until `showForkReady` or `toast.dismiss` replaces it. */
export function showForkProgress(kind: ForkKind, t: Translator): string {
  return toast.loading(t(kind === 'join' ? 'fork.creatingChat' : 'fork.creating'));
}

/**
 * The link is for an owner who has left the page that would open the fork itself. `otherFiles`: it
 * did not get the files its owner was told of.
 */
export function showForkReady(
  progress: string,
  { kind, to, otherFiles }: { kind: ForkKind; to: TaskTarget; otherFiles: boolean },
  t: Translator,
): void {
  const join = kind === 'join';
  toast.success(
    (shown) => (
      <span className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span>
          {t(join ? 'fork.readyChat' : otherFiles ? 'fork.readyOtherFiles' : 'fork.ready')}
        </span>
        <TaskLink
          to={to}
          onClick={() => toast.dismiss(shown.id)}
          className="ui-focus-ring rounded-sm ui-link"
        >
          {t(join ? 'fork.openChat' : 'fork.open')}
        </TaskLink>
      </span>
    ),
    { id: progress, duration: 8000 },
  );
}
