import { useLocale, useT } from '@/components/providers';
import { About } from '@/components/ui/About';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { FileChangesApi } from '@/lib/api/agents/fileRestores';
import '@/lib/i18n/dictionaries/restoreDialog';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { say, type TranslationKey } from '@/lib/i18n/translate';
import type { Restore } from './useRestore';

/** What happens to the files, the most drastic first. */
const PARTS = [
  ['goes', 'restore.goes'],
  ['changes', 'restore.changes'],
  ['returns', 'restore.returns'],
  ['left_alone', 'restore.leftAlone'],
] as const;

function Changes({ changes }: { changes: FileChangesApi }) {
  const { locale, t } = useLocale();
  const number = (count: number) => count.toLocaleString(LOCALE_HTML_LANG[locale]);
  return (
    <div className="space-y-3">
      {PARTS.map(([part, words]) => {
        const { count, paths } = changes[part];
        if (!count) return null;
        return (
          <section key={part}>
            <h3 className="font-medium text-foreground">
              {t(`${words}.${count === 1 ? 'one' : 'other'}`, { count: number(count) })}
            </h3>
            <ul className="mt-1 max-h-32 overflow-y-auto font-mono text-xs leading-5">
              {paths.map((path) => (
                <li key={path} className="break-all">
                  {path}
                </li>
              ))}
              {count > paths.length ? (
                <li className="font-sans">
                  {t('restore.more', { count: number(count - paths.length) })}
                </li>
              ) : null}
            </ul>
          </section>
        );
      })}
    </div>
  );
}

/** What a restore covers, and what it would do to the files now. */
export function RestorePreview({
  restore,
  scope,
  blocked,
}: {
  restore: Restore;
  scope: TranslationKey;
  /** Why no files can be restored now. */
  blocked: TranslationKey | null;
}) {
  const t = useT();
  const { changes, unread } = restore;
  if (restore.nothing) return <p>{t('restore.nothing')}</p>;
  return (
    <>
      <p>
        {t(scope)}{' '}
        <About name={t('restore.aboutName')}>
          <p>{t('restore.aboutPackages')}</p>
          <p>{t('restore.aboutOpen')}</p>
          <p>{t('restore.aboutAgents')}</p>
        </About>
      </p>
      {blocked ? (
        <p>{t(blocked)}</p>
      ) : changes ? (
        <Changes changes={changes} />
      ) : unread ? (
        <RetryNotice message={say(t, unread)} onRetry={restore.compareAgain} />
      ) : (
        <LoadingLine>{t('restore.comparing')}</LoadingLine>
      )}
    </>
  );
}
