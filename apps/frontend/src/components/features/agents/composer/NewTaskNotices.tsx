'use client';

import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { say, type Message } from '@/lib/i18n/translate';

/**
 * The lines under New task that say what stops or limits a run: skills that
 * did not load, a `/goal` with no objective, a model that cannot run, a
 * requested repository that is not on offer, and the last error.
 */
export function NewTaskNotices({
  skillLibrary,
  goalHint,
  unavailableHint,
  unavailableRepo,
  disconnected,
  error,
  config,
  refreshing,
  refreshRepositories,
}: {
  skillLibrary: { error: Message | null; reload: () => Promise<void> };
  goalHint: string | null;
  unavailableHint: string;
  unavailableRepo: string | null;
  disconnected: boolean;
  error: string | null;
  config: AgentConfigApi | null;
  refreshing: boolean;
  refreshRepositories: () => Promise<void>;
}) {
  const t = useT();
  return (
    <>
      {skillLibrary.error ? (
        <div className="mt-3 text-center text-sm text-red-600 dark:text-red-400" role="alert">
          {t('skills.startWithDefaults', { reason: say(t, skillLibrary.error) })}{' '}
          <button type="button" onClick={() => void skillLibrary.reload()} className="underline">
            {t('skills.retryLoading')}
          </button>
        </div>
      ) : null}

      {/* `/goal` on its own is not an objective. It is consumed rather than
          sent to the model, and this is where the owner is told what is
          missing — beside the box the token is still sitting in. */}
      {goalHint ? (
        <p className="mt-3 text-center text-[13px] text-gray-500 dark:text-gray-400" role="status">
          {goalHint}
        </p>
      ) : null}

      <p
        hidden={!unavailableHint}
        className="mt-3 text-center text-[13px] text-status-error"
        role="status"
      >
        {unavailableHint}
      </p>
      {unavailableRepo && !disconnected ? (
        <p className="mt-3 text-center text-[13px] text-gray-500 dark:text-gray-400" role="status">
          {t('composer.repositoryUnavailable', { repo: unavailableRepo })}
        </p>
      ) : null}

      {error ? (
        <p className="mt-3 text-center text-[13px] text-red-600 dark:text-red-400" role="alert">
          {error}
          {!config && (
            <button
              type="button"
              disabled={refreshing}
              onClick={() => void refreshRepositories()}
              className="ml-2 underline"
            >
              {t('common.retry')}
            </button>
          )}
        </p>
      ) : null}
    </>
  );
}
