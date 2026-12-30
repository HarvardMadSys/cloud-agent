'use client';

import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import { useCompanionShelf } from '@/components/features/profile/useCompanionShelf';
import { PencilIcon } from '@/components/ui/icons';
import type { UserProfile } from '@/lib/api/userProfile';
import '@/lib/i18n/dictionaries/companions';

/**
 * The companion's `tile` as the button that opens the others. On a first visit a line under it
 * says so, and then names the one the owner chose. In a short window the line is closer, so that
 * it fits in the room over the task box, which must not move.
 */
export function CompanionButton({
  userId,
  profile,
  firstVisit,
  tile,
}: {
  userId: string;
  profile: UserProfile;
  firstVisit: boolean;
  tile: ReactNode;
}) {
  const t = useT();
  const { open, button, shelf } = useCompanionShelf(userId, { likely: firstVisit });
  const chosen = profile.companion_chosen ? t(`companion.${profile.companion}`) : null;
  return (
    <>
      <button
        {...button}
        aria-label={chosen ? t('companions.change', { name: chosen }) : t('companions.choose')}
        className="group ui-focus-ring ui-press-wide flex flex-col items-center rounded-2xl"
      >
        <span className="relative">
          {tile}
          <span
            aria-hidden="true"
            className={`absolute -bottom-1 -right-1 flex h-6 w-6 items-center justify-center rounded-full border border-border bg-surface-raised text-secondary shadow-sm transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100 ${open ? '' : 'opacity-0'}`}
          >
            <PencilIcon size={12} />
          </span>
        </span>
        {firstVisit ? (
          <span
            className={`-mb-2.5 mt-1 px-2 text-[13px] font-medium leading-4 [@media(min-height:800px)]:mb-0 [@media(min-height:800px)]:mt-1.5 [@media(min-height:800px)]:leading-5 ${chosen ? 'text-secondary' : 'text-accent'}`}
          >
            {chosen ?? t('companions.choose')}
          </span>
        ) : null}
      </button>
      {shelf}
    </>
  );
}
