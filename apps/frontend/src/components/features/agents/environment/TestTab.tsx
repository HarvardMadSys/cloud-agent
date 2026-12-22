'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { cancelEnvironmentRun } from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentRun } from '@/lib/api/environments';
import { EnvironmentSteps, StateBadge } from './EnvironmentStatus';
import { ErrorText } from '@/components/ui/ErrorText';

/**
 * The environment dialog's Test tab: the latest test's state and steps, and
 * whether it tested an older version than the one being edited.
 */
export function TestTab({
  run,
  runVersion,
  testing,
  dirty,
  value,
  globals,
  snapshotsEnabled,
  testButton,
  setRun,
  perform,
}: {
  run: EnvironmentRun | null;
  /** The environment and global revisions the run tested, when known. */
  runVersion: { revision: number; global: number } | null;
  /** Whether the run is still working. */
  testing: boolean;
  /** Whether the dialog holds changes not yet saved. */
  dirty: boolean;
  value: EnvironmentConfig;
  globals: EnvironmentConfig;
  snapshotsEnabled: boolean;
  /** The dialog's button that starts a test, which takes focus once one is cancelled. */
  testButton: RefObject<HTMLButtonElement>;
  setRun: (run: EnvironmentRun) => void;
  perform: (action: () => Promise<unknown>) => Promise<void>;
}) {
  const t = useT();
  const testIsOlder =
    !!run &&
    (dirty ||
      (runVersion !== null &&
        (runVersion.revision !== value.revision || runVersion.global !== globals.revision)));
  return (
    <div className="space-y-4">
      <p className="text-sm text-secondary">{t('environment.testHelp')}</p>
      {run ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <StateBadge state={run.state} />
            {run.base_sha ? (
              <span className="font-mono text-xs text-muted">
                {t('environment.testedCommit', { sha: run.base_sha.slice(0, 8) })}
              </span>
            ) : null}
            {testing ? (
              <button
                type="button"
                className="ui-button ui-button-ghost ml-auto"
                onClick={() =>
                  void perform(async () => {
                    setRun(await cancelEnvironmentRun(run.id));
                    // This button goes with the run; the one that starts the next stays.
                    testButton.current?.focus();
                  })
                }
              >
                {t('environment.cancelTest')}
              </button>
            ) : null}
          </div>
          {testIsOlder ? (
            <p className="text-xs text-status-warning">{t('environment.olderTest')}</p>
          ) : null}
          {run.detail ? <ErrorText className="text-sm">{run.detail}</ErrorText> : null}
          <EnvironmentSteps steps={run.steps} />
          {snapshotsEnabled && run.state === 'succeeded' && value.setup_script ? (
            <p className="text-xs text-secondary">{t('environment.snapshot.prebuildAfterTest')}</p>
          ) : null}
        </div>
      ) : (
        <p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-sm text-secondary">
          {t('environment.noTest')}
        </p>
      )}
    </div>
  );
}
