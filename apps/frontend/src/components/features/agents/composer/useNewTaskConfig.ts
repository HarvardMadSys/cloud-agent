'use client';

import { useCallback, useState, type Dispatch, type RefObject, type SetStateAction } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import { failure, type Message } from '@/lib/i18n/translate';
import { REPOSITORIES_RECHECK_MS, SOURCE_CONTROL_RECHECK_MS } from '../sourceControlRecovery';
import { sourceControlState, withKnownRepos } from './repositoryChoice';
import { useComposerConfig } from './useComposerConfig';

/**
 * New task's read of the account's choices: each answer is applied to the repository, agent and
 * models on screen, and a failed read says so in `loadError`, until the next answer. `locked` while
 * the configured GitHub App failed to load.
 */
export function useNewTaskConfig({
  config,
  setConfig,
  setProvisional,
  taskBox,
  adoptModels,
  configRead,
  settleRepo,
  setRuntime,
  userId,
}: {
  config: AgentConfigApi | null;
  setConfig: Dispatch<SetStateAction<AgentConfigApi | null>>;
  setProvisional: (provisional: boolean) => void;
  taskBox: RefObject<HTMLTextAreaElement>;
  adoptModels: (config: AgentConfigApi, provisional?: boolean) => void;
  configRead: (config: AgentConfigApi) => void;
  settleRepo: (config: AgentConfigApi) => void;
  setRuntime: Dispatch<SetStateAction<string>>;
  userId?: string;
}) {
  // On its own: an answer must not take away what sending the task or an upload said.
  const [loadError, setLoadError] = useState<Message | null>(null);

  const applyConfig = useCallback(
    (cfg: AgentConfigApi, kept = false) => {
      // This locks the box, and a browser may keep the caret in it, where every key is lost.
      if (cfg.github_load_status === 'unavailable') taskBox.current?.blur();
      setConfig((shown) => withKnownRepos(cfg, shown));
      setProvisional(kept);
      adoptModels(cfg, kept);
      // What a kept answer does not offer may have been added since: it takes no choice away.
      if (kept) return;
      setLoadError(null);
      configRead(cfg);
      // A re-read keeps every choice still on offer and drops only the others.
      settleRepo(cfg);
      setRuntime((current) => (current && cfg.runtimes.includes(current) ? current : ''));
    },
    [adoptModels, configRead, setConfig, setProvisional, settleRepo, setRuntime, taskBox],
  );

  // A configured App that failed to load stops every new task, a temporary workspace's too: the
  // create endpoint answers 503 until it is back.
  const locked = config?.github_load_status === 'unavailable';
  const {
    loading,
    refreshing: configRefreshing,
    refresh: refreshConfig,
  } = useComposerConfig(
    applyConfig,
    (cause) => {
      setProvisional(false);
      setConfig((current) => (current?.github_load_status === 'unavailable' ? current : null));
      setLoadError(failure(cause, 'composer.loadConfigFailed'));
    },
    locked
      ? SOURCE_CONTROL_RECHECK_MS
      : sourceControlState(config).reading
        ? REPOSITORIES_RECHECK_MS
        : null,
    userId,
    // However recent, the kept answer can predate the owner's newest turn, whose model a new task
    // starts on.
    true,
  );

  return { applyConfig, locked, loading, loadError, configRefreshing, refreshConfig };
}
