'use client';

import { useT } from '@/components/providers';
import { TRICKS, useTricksFound } from '@/components/features/agents/composer/nimbo/found';
import { TrickPicture, TrickUnfound } from '@/components/features/agents/composer/nimbo/trickArt';
import { SettingsRow } from '@/components/ui/SettingsRows';

/**
 * Nimbo's tricks: which of its reactions on New task this account has found, each as a picture
 * with its name. One that is not found yet tells nothing of itself. The list follows what another
 * tab finds. `weather` says whether the account can meet its weather, which is a trick only then,
 * or once it was found.
 */
export function NimboTricks({ account, weather }: { account?: string; weather: boolean }) {
  const t = useT();
  const [found] = useTricksFound(account);
  const listed = TRICKS.filter(
    (trick) => trick !== 'weather' || weather || found.weather !== undefined,
  );
  const count = listed.filter((trick) => found[trick] !== undefined).length;
  return (
    <SettingsRow
      title={t('nimbo.tricks.title')}
      titleId="settings-nimbo-tricks"
      about={<p>{t('nimbo.tricks.about')}</p>}
      details={
        <ul
          role="list"
          aria-labelledby="settings-nimbo-tricks"
          className="grid grid-cols-3 gap-x-2 gap-y-4 pt-2 sm:grid-cols-[repeat(auto-fill,minmax(5.25rem,1fr))]"
        >
          {listed.map((trick) => (
            <li
              key={trick}
              className="ui-nimbo-trick flex min-w-0 flex-col items-center gap-2 pt-2 text-center"
            >
              {found[trick] === undefined ? (
                <>
                  <TrickUnfound />
                  <span className="sr-only">{t('nimbo.tricks.unfound')}</span>
                </>
              ) : (
                <>
                  <TrickPicture trick={trick} />
                  <span className="max-w-full text-balance break-words text-xs leading-4 text-secondary">
                    {t(`nimbo.trick.${trick}`)}
                  </span>
                </>
              )}
            </li>
          ))}
        </ul>
      }
    >
      <span className="tabular-nums text-secondary">
        {t('nimbo.tricks.count', { found: count, all: listed.length })}
      </span>
    </SettingsRow>
  );
}
