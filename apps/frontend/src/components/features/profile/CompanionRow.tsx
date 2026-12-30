'use client';

import { useRef } from 'react';
import { useT } from '@/components/providers';
import { buttonClass } from '@/components/ui/Button';
import { PopupChevron } from '@/components/ui/PopupChevron';
import { SettingsRow } from '@/components/ui/SettingsRows';
import '@/lib/i18n/dictionaries/companions';
import { useCompanionShelf } from './useCompanionShelf';
import { useLastUserProfile } from './useUserProfile';

/** The companion, and the others to choose from. A pick is saved at once, not with the form. */
export function CompanionRow({ userId, disabled }: { userId: string; disabled: boolean }) {
  const t = useT();
  const profile = useLastUserProfile(userId);
  const row = useRef<HTMLDivElement>(null);
  const { open, button, shelf } = useCompanionShelf(userId, { under: row });
  const name = profile ? t(`companion.${profile.companion}`) : null;
  return (
    <div ref={row}>
      <SettingsRow title={t('settings.profile.companion')}>
        <button
          {...button}
          disabled={disabled || !profile}
          aria-label={name ? t('companions.change', { name }) : t('companions.choose')}
          // Wide enough for any name: a phone's row has its height before the name is known.
          className={`${buttonClass('secondary')} gap-2 !pl-1.5 phone:min-w-40`}
        >
          <span className="h-6 w-6 shrink-0 overflow-hidden rounded-full">
            {profile ? (
              // Drawn by the server as inline SVG. The button names it.
              // eslint-disable-next-line @next/next/no-img-element
              <img src={profile.companion_data_url} alt="" className="h-full w-full" />
            ) : null}
          </span>
          {name ?? '—'}
          <PopupChevron open={open} />
        </button>
        {shelf}
      </SettingsRow>
    </div>
  );
}
