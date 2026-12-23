'use client';

import { useT } from '@/components/providers';
import type { AgentConfigApi } from '@/lib/api/agents';
import { say, type Message } from '@/lib/i18n/translate';
import { ErrorText } from '@/components/ui/ErrorText';
import { RetryNotice } from '@/components/ui/RetryNotice';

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
        <RetryNotice
          layout="inline"
          className="mt-3 text-center text-sm"
          message={t('skills.startWithDefaults', { reason: say(t, skillLibrary.error) })}
          label={t('skills.retryLoading')}
          onRetry={() => void skillLibrary.reload()}
        />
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
        <RetryNotice
          layout="inline"
          className="mt-3 text-center text-[13px]"
          message={error}
          busy={refreshing}
          onRetry={config ? undefined : () => void refreshRepositories()}
        />
      ) : null}
    </>
  );
}
