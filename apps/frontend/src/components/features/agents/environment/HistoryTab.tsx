'use client';

import { useT } from '@/components/providers';
import { restoreEnvironment } from '@/lib/api/environments';
import type { EnvironmentConfig } from '@/lib/api/environments';
import { variableCount } from './EnvironmentStatus';
import { RestoreVersion } from './RestoreVersion';
import { SCRIPTS } from './ScriptsTab';

/**
 * The environment dialog's History tab: each saved version, with Restore for
 * every version but the current one.
 */
export function HistoryTab({
  history,
  value,
  global,
  busy,
  restoring,
  setRestoring,
  adopt,
  perform,
  focusHistoryTab,
}: {
  /** The saved versions, or null while they are read. */
  history: EnvironmentConfig[] | null;
  value: EnvironmentConfig;
  /** Whether these are the owner's global variables. */
  global: boolean;
  busy: boolean;
  /** The revision whose restore is being confirmed. */
  restoring: number | null;
  setRestoring: (revision: number | null) => void;
  adopt: (next: EnvironmentConfig) => void;
  perform: (action: () => Promise<unknown>) => Promise<void>;
  /** Give focus to the History tab, which stays while the history is read again. */
  focusHistoryTab: () => void;
}) {
  const t = useT();
  return !history ? (
    <p role="status" className="text-sm text-muted">
      {t('environment.loading')}
    </p>
  ) : history.length === 0 ? (
    <p className="text-sm text-secondary">{t('environment.historyEmpty')}</p>
  ) : (
    <ol className="space-y-2">
      {history.map((version) => (
        <li key={version.revision} className="rounded-lg border border-border">
          <details>
            <summary className="flex cursor-pointer flex-wrap items-center gap-2 px-3 py-2 text-sm hover:bg-surface-hover">
              <span className="font-medium">
                {t('environment.versionLabel', { revision: version.revision })}
              </span>
              {version.revision === value.revision ? (
                <span className="rounded-full bg-accent-subtle px-2 py-0.5 text-xs text-accent">
                  {t('environment.currentVersion')}
                </span>
              ) : null}
              <span className="text-xs text-muted">
                {variableCount(t, version.variables.length)}
              </span>
              {version.created_at ? (
                <time dateTime={version.created_at} className="ml-auto text-xs text-muted">
                  {new Date(version.created_at).toLocaleString()}
                </time>
              ) : null}
            </summary>
            <div className="space-y-3 border-t border-border px-3 py-3 text-sm">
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
                    <pre className="max-h-32 overflow-auto whitespace-pre-wrap rounded-md bg-surface-muted p-2 font-mono text-xs">
                      {version[key]}
                    </pre>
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
                  busy={busy}
                  next={value.revision + 1}
                  onConfirming={(open) => setRestoring(open ? version.revision : null)}
                  onRestore={() =>
                    void perform(async () => {
                      adopt(
                        await restoreEnvironment(
                          value.id!,
                          value.revision,
                          version.revision,
                          global,
                        ),
                      );
                      setRestoring(null);
                      // The history is read again, without the confirmation.
                      focusHistoryTab();
                    })
                  }
                />
              )}
            </div>
          </details>
        </li>
      ))}
    </ol>
  );
}
