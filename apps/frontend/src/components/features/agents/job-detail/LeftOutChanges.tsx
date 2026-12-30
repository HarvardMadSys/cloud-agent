'use client';

import { useLocale } from '@/components/providers';
import type { AgentGitWorkspaceApi } from '@/lib/api/agents';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';

/** Paths named at once. */
const MAX_NAMED = 20;

/** The changed paths a read of the workspace could name and not show, and why. */
export function LeftOutChanges({ of: view }: { of: AgentGitWorkspaceApi | null }) {
  const { locale, t } = useLocale();
  const paths = view?.left_out ?? [];
  if (!paths.length) return null;
  const more = paths.length - MAX_NAMED;
  return (
    <section
      aria-label={t('gitPanel.leftOut')}
      className="rounded-xl border border-border px-4 py-3 text-[12px]"
    >
      <p className="font-medium text-foreground">{t('gitPanel.leftOut')}</p>
      <ul className="mt-1.5 space-y-1">
        {paths.slice(0, MAX_NAMED).map(({ path, reason }) => (
          <li key={path} className="flex flex-wrap gap-x-3">
            <span className="min-w-0 break-all font-mono text-secondary">{path}</span>
            <span className="text-secondary">{t(`gitPanel.leftOut.${reason}`)}</span>
          </li>
        ))}
      </ul>
      {more > 0 ? (
        <p className="mt-1.5 text-secondary">
          {t('gitPanel.leftOut.more', { count: more.toLocaleString(LOCALE_HTML_LANG[locale]) })}
        </p>
      ) : null}
    </section>
  );
}
