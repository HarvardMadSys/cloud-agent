'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { cancelEnvironmentRun } from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentRun } from '@/lib/api/environments';
import type { Action } from '@/lib/useAction';
import { EnvironmentSteps, StateBadge } from './EnvironmentStatus';
import { About } from '@/components/ui/About';
import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { ErrorText } from '@/components/ui/ErrorText';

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
  /** What the run tested, when known. */
  runVersion: { revision: number; global: number } | null;
  testing: boolean;
  dirty: boolean;
  value: EnvironmentConfig;
  globals: EnvironmentConfig;
  snapshotsEnabled: boolean;
  /** The dialog's button that starts a test, which takes focus once one is cancelled. */
  testButton: RefObject<HTMLButtonElement>;
  setRun: (run: EnvironmentRun) => void;
  perform: Action<never>['run'];
}) {
  const t = useT();
  const testIsOlder =
    !!run &&
    (dirty ||
      (runVersion !== null &&
        (runVersion.revision !== value.revision || runVersion.global !== globals.revision)));
  return (
    <div className="space-y-4">
      {run ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <StateBadge state={run.state} />
            <About name={t('environment.runTest')}>{t('environment.testEffects')}</About>
            {run.base_sha ? (
              <span className="font-mono text-xs text-muted">
                {t('environment.testedCommit', { sha: run.base_sha.slice(0, 8) })}
              </span>
            ) : null}
            {testing ? (
              <Button
                look="ghost"
                className="ml-auto"
                onClick={() =>
                  void perform(async () => {
                    setRun(await cancelEnvironmentRun(run.id));
                    // This button goes with the run; the one that starts the next stays.
                    testButton.current?.focus();
                  })
                }
              >
                {t('environment.cancelTest')}
              </Button>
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
        <EmptyState boxed>
          {t('environment.noTest')} {t('environment.testEffects')}
        </EmptyState>
      )}
    </div>
  );
}
