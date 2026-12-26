import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { Tooltip } from '@/components/ui/Tooltip';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { failure, say, type Message } from '@/lib/i18n/translate';
import { namedProjectKey } from '@/lib/temporaryWorkspace';
import { DeferredCreateRepositoryDialog } from '../composer/DeferredCreateRepositoryDialog';
import { DeferredProjectDialog } from '../projects/DeferredProjectDialog';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';

export function AddWorkspaceIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      aria-hidden="true"
    >
      <path
        d="M14 6h-4L8 3H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7M19 2v8m-4-4h8"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Add a single-repository or multi-repository project to this account's sidebar. */
export function AddWorkspace({
  userId,
  existing,
  onSelect,
}: {
  userId?: string;
  existing: string[];
  onSelect: (repo: string) => void;
}) {
  const t = useT();
  const trigger = useRef<HTMLButtonElement>(null);
  const [openFor, setOpenFor] = useState<string | null>(null);
  const [creatingFor, setCreatingFor] = useState<string | null>(null);
  const [addedRepo, setAddedRepo] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [data, setData] = useState<{
    userId?: string;
    config?: AgentConfigApi;
    error?: Message;
  }>({});

  const open = Boolean(openFor && openFor === userId);
  const config = data.userId === userId ? data.config : undefined;
  const error = data.userId === userId ? data.error : undefined;

  const close = () => {
    setOpenFor(null);
    setAddedRepo(null);
    trigger.current?.focus();
  };

  useEffect(() => {
    if (!open || !userId) return;
    let cancelled = false;
    setData({ userId });
    getAgentConfig()
      .then((nextConfig) => {
        if (!cancelled) setData({ userId, config: nextConfig });
      })
      .catch((cause: unknown) => {
        if (!cancelled) setData({ userId, error: failure(cause, 'composer.loadConfigFailed') });
      });
    return () => {
      cancelled = true;
    };
  }, [open, userId, retry]);

  return (
    <>
      <Tooltip content={t('sidebar.addWorkspace')}>
        <button
          ref={trigger}
          type="button"
          aria-label={t('sidebar.addWorkspace')}
          aria-haspopup="dialog"
          aria-expanded={open}
          disabled={!userId}
          className={`${SIDEBAR_ICON_BUTTON} disabled:opacity-50`}
          onClick={() => {
            if (open) return close();
            if (!userId) return;
            setAddedRepo(null);
            setData({ userId });
            setOpenFor(userId);
          }}
        >
          <AddWorkspaceIcon />
        </button>
      </Tooltip>
      {open ? (
        <DeferredProjectDialog
          availableRepos={config?.repos ?? []}
          existingProjectNames={(config?.named_projects ?? []).map((item) => item.name)}
          existingSingleRepos={existing}
          addedRepo={addedRepo}
          onConsumedAddedRepo={() => setAddedRepo(null)}
          reposLoading={!config && error === undefined}
          reposError={error !== undefined ? say(t, error) : null}
          onRetryRepos={() => setRetry((value) => value + 1)}
          githubConnected={config ? config.github_connected : true}
          showManageLink
          onCreateRepository={() => {
            if (userId) setCreatingFor(userId);
          }}
          returnFocus={trigger}
          onClose={close}
          onSelectSingleRepo={(repo) => onSelect(repo)}
          onSaved={(saved) => onSelect(namedProjectKey(saved.id))}
        />
      ) : null}
      <DeferredCreateRepositoryDialog
        key={userId}
        open={Boolean(userId && creatingFor === userId)}
        onClose={() => setCreatingFor(null)}
        onAvailable={(repo, freshConfig) => {
          setData({ userId, config: freshConfig });
          setCreatingFor(null);
          setAddedRepo(repo);
        }}
      />
    </>
  );
}
