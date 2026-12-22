'use client';

import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { say, type Message } from '@/lib/i18n/translate';
import { ErrorText } from '@/components/ui/ErrorText';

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
        <ErrorText as="div" className="mt-3 text-center text-sm" role="alert">
          {t('skills.startWithDefaults', { reason: say(t, skillLibrary.error) })}{' '}
          <button type="button" onClick={() => void skillLibrary.reload()} className="underline">
            {t('skills.retryLoading')}
          </button>
        </ErrorText>
      ) : null}

      {goalHint ? (
        <p className="mt-3 text-center text-[13px] text-secondary" role="status">
          {goalHint}
        </p>
      ) : null}

      <ErrorText hidden={!unavailableHint} className="mt-3 text-center text-[13px]" role="status">
        {unavailableHint}
      </ErrorText>
      {unavailableRepo && !disconnected ? (
        <p className="mt-3 text-center text-[13px] text-secondary" role="status">
          {t('composer.repositoryUnavailable', { repo: unavailableRepo })}
        </p>
      ) : null}

      {error ? (
        <ErrorText className="mt-3 text-center text-[13px]" role="alert">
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
        </ErrorText>
      ) : null}
    </>
  );
}
