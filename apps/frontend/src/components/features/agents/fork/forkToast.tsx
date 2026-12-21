'use client';

import Link from 'next/link';
import toast from 'react-hot-toast';
import type { Translator } from '@/lib/i18n/translate';

/** Say that a fork is being created, until `showForkReady` or `toast.dismiss` replaces it. */
export function showForkProgress(t: Translator): string {
  return toast.loading(t('fork.creating'));
}

/**
 * Say the fork is ready, in place of its progress, with a link to it. The page
 * that asked opens the fork itself; one the owner has left since does not, and
 * the link is how they get there.
 */
export function showForkReady(progress: string, forkJobId: string, t: Translator): void {
  toast.success(
    (shown) => (
      <span className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span>{t('fork.ready')}</span>
        <Link
          href={`/${encodeURIComponent(forkJobId)}`}
          onClick={() => toast.dismiss(shown.id)}
          className="ui-focus-ring rounded-sm text-accent underline-offset-2 hover:underline"
        >
          {t('fork.open')}
        </Link>
      </span>
    ),
    { id: progress, duration: 8000 },
  );
}
