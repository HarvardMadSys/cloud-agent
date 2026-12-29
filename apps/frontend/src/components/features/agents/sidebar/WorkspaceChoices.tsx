'use client';

import { useEffect, useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { MENU_EMPTY } from '@/components/ui/menuStyles';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { namedProjectKey } from '@/lib/temporaryWorkspace';
import { ProjectDialog } from '../projects/ProjectDialog';
import { DeferredCreateRepositoryDialog } from '../composer/DeferredCreateRepositoryDialog';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { failure, say, type Message } from '@/lib/i18n/translate';
import { usePoll } from '@/lib/usePoll';
import '@/lib/i18n/dictionaries/sourceControlNotice';
import { sourceControlState, withKnownRepos } from '../composer/repositoryChoice';
import { REPOSITORIES_RECHECK_MS, REPOSITORIES_RECHECKS_FAILED } from '../sourceControlRecovery';

function useWorkspaceConfig() {
  const [asked, setAsked] = useState({ retry: false });
  const askAgain = () => setAsked({ retry: true });
  const [reading, setReading] = useState(false);
  // `failed`: the reads in a row that found no more of a list still being read.
  const [{ config, error }, setData] = useState<{
    config?: AgentConfigApi;
    error?: Message;
    failed?: number;
  }>({});
  useEffect(() => {
    let cancelled = false;
    setData((shown) => ({ ...shown, error: undefined }));
    setReading(true);
    getAgentConfig(asked)
      .then((config) => {
        if (!cancelled) setData((before) => ({ config: withKnownRepos(config, before.config) }));
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        setData(({ config, failed = 0 }) =>
          config && sourceControlState(config).reading && failed + 1 < REPOSITORIES_RECHECKS_FAILED
            ? { config, failed: failed + 1 }
            : { config, error: failure(cause, 'composer.loadConfigFailed') },
        );
      })
      .finally(() => {
        if (!cancelled) setReading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [asked]);
  usePoll(
    () => setAsked({ retry: false }),
    !reading && !error && config && sourceControlState(config).reading
      ? REPOSITORIES_RECHECK_MS
      : null,
  );
  return { config, error, askAgain, reading, setData };
}

export function WorkspaceChoices({
  existing,
  trigger,
  onSelect,
  onClose,
}: {
  existing: string[];
  trigger: RefObject<HTMLButtonElement>;
  onSelect: (repo: string) => void;
  onClose: () => void;
}) {
  const t = useT();
  const { config, error, askAgain, reading, setData } = useWorkspaceConfig();
  const [creating, setCreating] = useState(false);
  const [addedRepo, setAddedRepo] = useState<string | null>(null);
  const state = sourceControlState(config ?? null);
  const notice = error ? (
    <RetryNotice
      layout="inline"
      className={MENU_EMPTY}
      message={say(t, error)}
      onRetry={askAgain}
    />
  ) : state.note === 'connect.stillReading' || state.note === 'connect.bodyWithheld' ? (
    <p role="status" className={MENU_EMPTY}>
      {t(state.note)}
    </p>
  ) : state.needs === 'github' ? (
    <RetryNotice
      layout="inline"
      tone="quiet"
      className={MENU_EMPTY}
      message={t('connect.titleUnreachable')}
      onRetry={askAgain}
      busy={reading}
    />
  ) : null;

  return (
    <>
      <ProjectDialog
        availableRepos={config?.repos ?? []}
        existingProjectNames={(config?.named_projects ?? []).map((item) => item.name)}
        existingSingleRepos={existing}
        addedRepo={addedRepo}
        onConsumedAddedRepo={() => setAddedRepo(null)}
        reposLoading={!config && error === undefined}
        reposNotice={notice}
        githubConnected={config?.github_connected ?? true}
        showManageLink={Boolean(config)}
        onCreateRepository={config ? () => setCreating(true) : undefined}
        returnFocus={trigger}
        onClose={onClose}
        onSelectSingleRepo={onSelect}
        onSaved={(saved) => onSelect(namedProjectKey(saved.id))}
      />
      <DeferredCreateRepositoryDialog
        open={creating}
        onClose={() => setCreating(false)}
        onAvailable={(repo, freshConfig) => {
          setData({ config: freshConfig });
          setCreating(false);
          setAddedRepo(repo);
        }}
      />
    </>
  );
}
