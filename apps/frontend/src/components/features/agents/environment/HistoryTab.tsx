'use client';

import { Disclosure } from '@/components/ui/Disclosure';
import { Badge } from '@/components/ui/Badge';
import { useLocale, useT } from '@/components/providers';
import { restoreEnvironment } from '@/lib/api/environments';
import type { EnvironmentConfig } from '@/lib/api/environments';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { variableCount } from './EnvironmentStatus';
import { RestoreVersion } from './RestoreVersion';
import { SCRIPTS } from './ScriptsTab';
import type { EnvironmentRequest, Perform } from './environmentRequest';
import { CodeBox } from '@/components/ui/CodeBox';

export function HistoryTab({
  history,
  value,
  global,
  busy,
  restoring,
  setRestoring,
  onNewest,
  adopt,
  perform,
  focusHistoryTab,
}: {
  /** Null while they are read. */
  history: EnvironmentConfig[] | null;
  value: EnvironmentConfig;
  global: boolean;
  busy: EnvironmentRequest | boolean;
  /** The revision whose restore is being confirmed. */
  restoring: number | null;
  setRestoring: (revision: number | null) => void;
  onNewest: <T>(request: Promise<T>) => Promise<T>;
  adopt: (next: EnvironmentConfig) => void;
  perform: Perform;
  /** The History tab stays while the history is read again. */
  focusHistoryTab: () => void;
}) {
  const t = useT();
  const { locale } = useLocale();
  return !history ? (
    <LoadingLine>{t('environment.loading')}</LoadingLine>
  ) : history.length === 0 ? (
    <EmptyState>{t('environment.historyEmpty')}</EmptyState>
  ) : (
    <ol className="space-y-2">
      {history.map((version) => (
        <li key={version.revision} className="rounded-lg border border-border">
          <Disclosure
            row
            className="rounded-[inherit]"
            summary={
              <>
                <span className="font-medium">
                  {t('environment.versionLabel', { revision: version.revision })}
                </span>
                {version.revision === value.revision ? (
                  <Badge tone="accent">{t('environment.currentVersion')}</Badge>
                ) : null}
                <span className="text-xs text-muted">
                  {variableCount(t, version.variables.length)}
                </span>
                {version.created_at ? (
                  <time dateTime={version.created_at} className="ml-auto text-xs text-muted">
                    {new Date(version.created_at).toLocaleString(LOCALE_HTML_LANG[locale])}
                  </time>
                ) : null}
              </>
            }
            summaryClassName="flex-wrap text-sm"
            bodyClassName="space-y-3 border-t border-border px-3 py-3 text-sm"
          >
            {version.variables.length ? (
              <ul className="space-y-1 text-xs">
                {version.variables.map((v) => (
                  <li key={v.name} className="flex gap-2">
                    <code className="text-foreground">{v.name}</code>
                    <span className="truncate text-secondary">
                      {v.secret ? t('environment.secret') : v.value}
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}
            {SCRIPTS.map(([key, label]) =>
              version[key] ? (
                <div key={key}>
                  <p className="mb-1 text-xs text-secondary">{t(label)}</p>
                  <CodeBox label={t(label)} height="sm">
                    {version[key]}
                  </CodeBox>
                </div>
              ) : null,
            )}
            {version.actions.length ? (
              <p className="text-xs text-secondary">
                {t('environment.tab.actions')}: {version.actions.map((a) => a.name).join(', ')}
              </p>
            ) : null}
            {version.revision === value.revision ? null : (
              <RestoreVersion
                confirming={restoring === version.revision}
                busy={busy === `restore ${version.revision}`}
                held={busy !== false}
                next={value.revision + 1}
                onConfirming={(open) => setRestoring(open ? version.revision : null)}
                onRestore={() =>
                  void perform(async () => {
                    adopt(
                      await onNewest(
                        restoreEnvironment(value.id!, value.revision, version.revision, global),
                      ),
                    );
                    setRestoring(null);
                    // The history is read again, without the confirmation.
                    focusHistoryTab();
                  }, `restore ${version.revision}`)
                }
              />
            )}
          </Disclosure>
        </li>
      ))}
    </ol>
  );
}
