import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useT } from '@/components/providers';
import {
  MENU_EMPTY,
  menuRowClass,
  MENU_FOOTER_ACTION_ACCENT,
  MENU_HEADING,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_SCROLL,
  MENU_SURFACE,
} from '@/components/ui/menuStyles';
import { useAnchoredPopover, popoverContainer } from '@/components/ui/anchoredPopover';
import { useDismissOutside } from '@/components/ui/useDismissOutside';
import { useTopLayerEscape } from '@/components/ui/useTopLayerEscape';
import { Tooltip } from '@/components/ui/Tooltip';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { CheckIcon, CloseIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import { moveFocusAmong } from '@/components/ui/listKeys';
import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { failure, say, type Message } from '@/lib/i18n/translate';
import { namedProjectKey } from '@/lib/temporaryWorkspace';
import { DeferredCreateRepositoryDialog } from '../composer/DeferredCreateRepositoryDialog';
import { DeferredProjectDialog } from '../projects/DeferredProjectDialog';
import { SIDEBAR_ICON_BUTTON } from './sidebarIconButton';
import { IconButton } from '@/components/ui/IconButton';

function tabStops(panel: HTMLElement): HTMLElement[] {
  return [...panel.querySelectorAll<HTMLElement>('button, input, a[href]')].filter(
    (element) => !element.matches(':disabled'),
  );
}

function AddWorkspaceFooter({
  config,
  onClose,
  onCreateProject,
  onCreateRepository,
}: {
  config?: AgentConfigApi;
  onClose: () => void;
  onCreateProject: () => void;
  onCreateRepository: () => void;
}) {
  const t = useT();
  if (!config) return null;
  return (
    <div className="shrink-0 border-t border-border p-1.5">
      <Link href="/settings/integrations" onClick={onClose} className={MENU_FOOTER_ACTION_ACCENT}>
        {t('sidebar.manageRepositories')}
      </Link>
      {config.github_connected ? (
        <>
          <button
            type="button"
            onClick={onCreateProject}
            className={`${menuRowClass({ accent: true })} font-medium`}
          >
            {t('projects.createAction')}
          </button>
          <button
            type="button"
            onClick={onCreateRepository}
            className={`${menuRowClass({ accent: true })} font-medium`}
          >
            {t('repositoryCreate.title')}
          </button>
        </>
      ) : null}
    </div>
  );
}

function AddWorkspaceDialogs({
  userId,
  creatingProjectFor,
  creatingFor,
  availableRepos,
  onCloseProject,
  onProjectSaved,
  onCloseRepository,
  onRepositoryAvailable,
}: {
  userId?: string;
  creatingProjectFor: string | null;
  creatingFor: string | null;
  availableRepos: string[];
  onCloseProject: () => void;
  onProjectSaved: (projectKey: string) => void;
  onCloseRepository: () => void;
  onRepositoryAvailable: (repo: string, config: AgentConfigApi) => void;
}) {
  return (
    <>
      {userId && creatingProjectFor === userId ? (
        <DeferredProjectDialog
          availableRepos={availableRepos}
          onClose={onCloseProject}
          onSaved={(saved) => onProjectSaved(namedProjectKey(saved.id))}
        />
      ) : null}
      <DeferredCreateRepositoryDialog
        key={userId}
        open={Boolean(userId && creatingFor === userId)}
        onClose={onCloseRepository}
        onAvailable={onRepositoryAvailable}
      />
    </>
  );
}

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

/** Add an accessible repository to this account's sidebar without creating a task. */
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
  const panel = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [openFor, setOpenFor] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [retry, setRetry] = useState(0);
  const [creatingFor, setCreatingFor] = useState<string | null>(null);
  const [creatingProjectFor, setCreatingProjectFor] = useState<string | null>(null);
  const [data, setData] = useState<{
    userId?: string;
    config?: AgentConfigApi;
    error?: Message;
  }>({});
  const open = Boolean(openFor && openFor === userId);
  const style = useAnchoredPopover(open, trigger, panel, {
    gap: 6,
    width: 288,
    maxWidth: 320,
    preferredHeight: 300,
    maxHeight: 360,
  });
  const [container, setContainer] = useState<HTMLElement | null>(null);
  useDismissOutside(open, [panel, trigger], () => setOpenFor(null));
  useTopLayerEscape(open, () => close(), trigger);
  const config = data.userId === userId ? data.config : undefined;
  const error = data.userId === userId ? data.error : undefined;
  const close = () => {
    setOpenFor(null);
    trigger.current?.focus();
  };
  useEffect(() => {
    if (!open || !userId) return;
    let cancelled = false;
    setData({ userId });
    getAgentConfig()
      .then((config) => {
        if (!cancelled) setData({ userId, config });
      })
      .catch((cause: unknown) => {
        if (!cancelled) setData({ userId, error: failure(cause, 'composer.loadConfigFailed') });
      });
    return () => {
      cancelled = true;
    };
  }, [open, userId, retry]);
  useEffect(() => {
    if (!open) return;
    input.current?.focus();
  }, [open]);
  const matches = [...new Set(config?.repos ?? [])].filter((repo) =>
    repo.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()),
  );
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
            setQuery('');
            setData({ userId });
            setContainer(popoverContainer(trigger.current));
            setOpenFor(userId);
          }}
        >
          <AddWorkspaceIcon />
        </button>
      </Tooltip>
      {open &&
        createPortal(
          <div
            ref={panel}
            role="dialog"
            aria-label={t('sidebar.addWorkspace')}
            tabIndex={-1}
            style={style}
            className={`${MENU_SURFACE} ${MENU_POSITIONED} w-72 max-w-[calc(100vw-16px)] outline-none`}
            onKeyDown={(event) => {
              if (event.key === 'Tab') {
                // The panel is portalled, so tabbing out of it closes it and the tab order resumes
                // from its button.
                const stops = tabStops(panel.current!);
                if (document.activeElement !== (event.shiftKey ? stops[0] : stops.at(-1))) return;
                if (event.shiftKey) event.preventDefault();
                close();
                return;
              }
              moveFocusAmong(
                event,
                panel.current!.querySelectorAll<HTMLElement>('[data-workspace-option]'),
                { field: input.current },
              );
            }}
          >
            <div className="flex items-center justify-between gap-2 px-1">
              <span className={MENU_HEADING}>{t('sidebar.addWorkspace')}</span>
              <IconButton onClick={close} label={t('sidebar.closeWorkspacePicker')} size="sm">
                <CloseIcon />
              </IconButton>
            </div>
            <SearchField
              ref={input}
              size="menu"
              type="text"
              value={query}
              label={t('sidebar.searchRepositories')}
              onChange={setQuery}
            />
            <div className={`${MENU_SCROLL} border-t border-border pt-1`}>
              {!config && error === undefined && (
                <p role="status" className={MENU_EMPTY}>
                  {t('common.loading')}
                </p>
              )}
              {error !== undefined && (
                <RetryNotice
                  layout="inline"
                  className={MENU_EMPTY}
                  message={say(t, error)}
                  onRetry={() => setRetry((v) => v + 1)}
                />
              )}
              {config?.github_connected &&
                matches.map((repo) => (
                  <button
                    key={repo}
                    type="button"
                    data-workspace-option
                    title={repo}
                    aria-label={
                      existing.includes(repo) ? `${repo} · ${t('sidebar.workspaceAdded')}` : repo
                    }
                    className={MENU_ROW}
                    onClick={() => {
                      onSelect(repo);
                      close();
                    }}
                  >
                    <span className="truncate">{repo}</span>
                    {existing.includes(repo) && <CheckIcon />}
                  </button>
                ))}
              {config && (!config.github_connected || !matches.length) && (
                <p className={`${MENU_EMPTY} !py-3`}>
                  {t(
                    !config.github_connected
                      ? 'temporaryWorkspace.connect'
                      : 'sidebar.noRepositories',
                  )}
                </p>
              )}
            </div>
            <AddWorkspaceFooter
              config={config}
              onClose={close}
              onCreateProject={() => {
                close();
                setCreatingProjectFor(userId!);
              }}
              onCreateRepository={() => {
                close();
                setCreatingFor(userId!);
              }}
            />
          </div>,
          container ?? document.body,
        )}
      <AddWorkspaceDialogs
        userId={userId}
        creatingProjectFor={creatingProjectFor}
        creatingFor={creatingFor}
        availableRepos={config?.repos ?? []}
        onCloseProject={() => {
          setCreatingProjectFor(null);
          trigger.current?.focus();
        }}
        onProjectSaved={onSelect}
        onCloseRepository={() => {
          setCreatingFor(null);
          trigger.current?.focus();
        }}
        onRepositoryAvailable={(repo, nextConfig) => {
          setData({ userId, config: nextConfig });
          onSelect(repo);
        }}
      />
    </>
  );
}
