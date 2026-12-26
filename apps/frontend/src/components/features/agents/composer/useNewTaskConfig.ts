'use client';

import { useCallback, useRef, type Dispatch, type RefObject, type SetStateAction } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import { failure, say, type Translator } from '@/lib/i18n/translate';
import { isNamedProject, TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { selectableRepos } from './repositoryChoice';
import { useComposerConfig } from './useComposerConfig';

/**
 * New task's read of the account's choices: each answer is applied to the repository, agent and
 * models on screen, and a failed read says so. `locked` while the configured GitHub App failed to
 * load.
 */
export function useNewTaskConfig({
  config,
  setConfig,
  setProvisional,
  taskBox,
  adoptModels,
  configRead,
  setRepo,
  setRuntime,
  setError,
  t,
  userId,
}: {
  config: AgentConfigApi | null;
  setConfig: Dispatch<SetStateAction<AgentConfigApi | null>>;
  setProvisional: (provisional: boolean) => void;
  taskBox: RefObject<HTMLTextAreaElement>;
  adoptModels: (config: AgentConfigApi, provisional?: boolean) => void;
  configRead: (config: AgentConfigApi) => void;
  setRepo: Dispatch<SetStateAction<string>>;
  setRuntime: Dispatch<SetStateAction<string>>;
  setError: (error: string | null) => void;
  t: Translator;
  userId?: string;
}) {
  // Depending on `t` would refetch the config on every language change.
  const tRef = useRef(t);
  tRef.current = t;

  const applyConfig = useCallback(
    (cfg: AgentConfigApi, kept = false) => {
      // This locks the box, and a browser may keep the caret in it, where every key is lost.
      if (cfg.github_load_status === 'unavailable') taskBox.current?.blur();
      setConfig(cfg);
      setProvisional(kept);
      adoptModels(cfg, kept);
      // What a kept answer does not offer may have been added since: it takes no choice away.
      if (kept) return;
      configRead(cfg);
      // A re-read keeps every choice still on offer and drops only the others.
      const repos = selectableRepos(cfg);
      setRepo((current) =>
        current === TEMPORARY_WORKSPACE ||
        (isNamedProject(current) && cfg.github_connected) ||
        (current && repos.includes(current))
          ? current
          : repos.length === 0
            ? TEMPORARY_WORKSPACE
            : '',
      );
      setRuntime((current) => (current && cfg.runtimes.includes(current) ? current : ''));
    },
    [adoptModels, configRead, setConfig, setProvisional, setRepo, setRuntime, taskBox],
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
      setError(say(tRef.current, failure(cause, 'composer.loadConfigFailed')));
    },
    locked,
    userId,
    // However recent, the kept answer can predate the owner's newest turn, whose model a new task
    // starts on.
    true,
  );

  return { applyConfig, locked, loading, configRefreshing, refreshConfig };
}
