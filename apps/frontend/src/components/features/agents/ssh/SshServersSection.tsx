'use client';

import { useCallback, useEffect, useId, useRef, useState, type RefObject } from 'react';
import { useT } from '@/components/providers';
import {
  MENU_ACTIONS,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
  menuRowClass,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import {
  deleteSshServer,
  listSshServers,
  rotateSshServerKey,
  type SshServerApi,
} from '@/lib/api/sshServers';
import { say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { ERROR_MESSAGES, getErrorMessage } from '@/lib/utils/errors';
import { SshCheckDialog } from './SshCheckDialog';
import { WAITING } from './SshDialogFrame';
import { SshServerDialog } from './SshServerDialog';
import { ErrorIcon } from '@/components/ui/ErrorText';

const ACTION = 'ui-button ui-button-secondary min-h-11';

/** The badge beside a server's name: Ready, or whether a check has failed yet. */
function statusLabel(server: SshServerApi): TranslationKey {
  if (server.status === 'ready') return 'ssh.statusReady';
  // The control plane clears the error once a check passes or the address changes.
  return server.last_check_error ? 'ssh.statusFailed' : 'ssh.statusPending';
}

/** The per-server overflow actions, with the shared menu keyboard contract. */
function ServerActionsMenu({
  label,
  manageLabel,
  editLabel,
  rotateLabel,
  deleteLabel,
  busy,
  onEdit,
  onRotate,
  onDelete,
  focusName,
}: {
  label: string;
  manageLabel: string;
  editLabel: string;
  rotateLabel: string;
  deleteLabel: string;
  busy: boolean;
  onEdit: () => void;
  onRotate: () => void;
  onDelete: () => void;
  /** Names the trigger (`data-focus`), for focus to come back to once a confirmation closes. */
  focusName: string;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 6, width: 192, maxWidth: 240, preferredHeight: 140, maxHeight: 320 },
  });
  const choose = (action: () => void) => {
    setOpen(false);
    action();
    trigger.current?.focus();
  };
  return (
    <>
      <button
        ref={trigger}
        type="button"
        data-focus={focusName}
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={popup.triggerKeyDown}
        className={ACTION}
      >
        {manageLabel}
      </button>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={label}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-48`}
          onKeyDown={popup.onKeyDown}
        >
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW}
            onClick={() => choose(onEdit)}
          >
            {editLabel}
          </button>
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            disabled={busy}
            className={busy ? menuRowClass({ disabled: true }) : MENU_ROW}
            onClick={() => choose(onRotate)}
          >
            {rotateLabel}
          </button>
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            className={MENU_ROW_DESTRUCTIVE}
            onClick={() => choose(onDelete)}
          >
            {deleteLabel}
          </button>
        </div>
      ) : null}
    </>
  );
}

function ServerIcon() {
  return (
    <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-border bg-surface-muted text-foreground">
      <svg
        className="h-5 w-5"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.6}
        aria-hidden="true"
      >
        <rect x="3" y="4" width="18" height="7" rx="2" />
        <rect x="3" y="13" width="18" height="7" rx="2" />
        <path strokeLinecap="round" d="M7 7.5h.01M7 16.5h.01" />
      </svg>
    </span>
  );
}

/**
 * The owner's SSH servers: add, check, rename, rotate the key, delete.
 * `heading` is the page's, which takes focus once a retried read lands.
 */
export function SshServersSection({ heading }: { heading?: RefObject<HTMLHeadingElement> }) {
  const t = useT();
  const [servers, setServers] = useState<SshServerApi[]>([]);
  const [configured, setConfigured] = useState(true);
  const [loading, setLoading] = useState(true);
  // Kept as a key and its values, or the service's words, and translated as
  // they are shown: a change of language says them again in the new one.
  const [error, setError] = useState<Message | null>(null);
  const [notice, setNotice] = useState<Message | null>(null);
  const [editing, setEditing] = useState<SshServerApi | 'new' | null>(null);
  const [checking, setChecking] = useState<SshServerApi | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const latest = useRef(0);
  // A button can go with what it did: a confirmation that closes, a server
  // deleted. `refocus` names, by `data-focus`, the buttons to give focus to
  // once the rows are drawn: the first that can take it does, else Add server.
  // Focus the owner moved elsewhere meanwhile stays.
  const section = useRef<HTMLElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);
  const confirmPrompt = useId();
  const [refocus, setRefocus] = useState<string[] | null>(null);
  useEffect(() => {
    if (!refocus) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const buttons = [
      ...(section.current?.querySelectorAll<HTMLButtonElement>('[data-focus]') ?? []),
    ];
    const target = refocus
      .map((name) => buttons.find((button) => button.dataset.focus === name && !button.disabled))
      .find(Boolean);
    (target ?? addButton.current)?.focus();
  }, [refocus]);
  // An error on screen stays while the servers are read again, its Retry
  // waiting with focus. Once they are read, the alert goes, Retry with it, and
  // the page's heading takes focus; refused, the alert says so again, with
  // focus still on Retry.
  const [toHeading, setToHeading] = useState(false);
  const [failedReads, setFailedReads] = useState(0);
  useEffect(() => {
    if (!toHeading) return;
    setToHeading(false);
    const active = document.activeElement;
    if (!active || active === document.body) heading?.current?.focus();
  }, [heading, toHeading]);

  // Not `t`: a change of language re-renders the section from what it holds,
  // and reading the servers again would send a second request, disable Add
  // server while it was on its way, and clear an error on screen.
  const load = useCallback(async () => {
    const request = ++latest.current;
    setLoading(true);
    try {
      const found = await listSshServers();
      if (request !== latest.current) return undefined;
      setServers(found.servers);
      setConfigured(found.configured);
      setError(null);
      return found.servers;
    } catch (cause) {
      if (request === latest.current) {
        // With neither a known code nor words of its own, an error gets
        // getErrorMessage's generic English sentence, or keeps a message of
        // only spaces: say the section's own.
        const said = getErrorMessage(cause);
        setError(
          !said.trim() || said === ERROR_MESSAGES.UNKNOWN_ERROR
            ? { key: 'ssh.loadFailed' }
            : { text: said },
        );
        setFailedReads((count) => count + 1);
      }
      return undefined;
    } finally {
      if (request === latest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const replace = useCallback((server: SshServerApi) => {
    setServers((old) =>
      old.some((row) => row.id === server.id)
        ? old.map((row) => (row.id === server.id ? server : row))
        : [...old, server],
    );
  }, []);

  async function retry() {
    if (loading) return;
    if (await load()) setToHeading(true);
  }

  async function rotate(server: SshServerApi) {
    setBusy(server.id);
    setError(null);
    setNotice(null);
    try {
      const next = await rotateSshServerKey(server);
      replace(next);
      setChecking(next);
    } catch (cause) {
      setError({ text: getErrorMessage(cause) });
    } finally {
      setBusy(null);
    }
  }

  async function remove(server: SshServerApi) {
    if (busy === server.id) return;
    setBusy(server.id);
    setError(null);
    setNotice(null);
    try {
      await deleteSshServer(server);
      // The next server's first button takes focus, else the one before's, else Add server.
      const at = servers.findIndex((row) => row.id === server.id);
      const near = servers[at + 1] ?? servers[at - 1];
      setRefocus(near ? [`check:${near.id}`, `manage:${near.id}`] : []);
      setServers((old) => old.filter((row) => row.id !== server.id));
      setNotice({ key: 'ssh.deleted', vars: { name: server.name } });
    } catch (cause) {
      setError({ text: getErrorMessage(cause) });
      // The question closes: back to Manage, where Delete was chosen.
      setRefocus([`manage:${server.id}`]);
    } finally {
      setBusy(null);
      setConfirming(null);
    }
  }

  return (
    <section
      ref={section}
      aria-label={t('settings.ssh')}
      className="ui-card mt-6 bg-surface px-3 sm:px-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 py-3">
        <p className="min-w-0 flex-1 text-xs leading-5 text-secondary">{t('ssh.risk')}</p>
        <button
          ref={addButton}
          type="button"
          disabled={!configured || loading}
          onClick={() => setEditing('new')}
          className="ui-button ui-button-primary min-h-11"
        >
          {t('ssh.add')}
        </button>
      </div>
      {notice ? (
        <p
          role="status"
          className="mb-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 dark:border-emerald-500/25 dark:bg-emerald-500/10 dark:text-emerald-300"
        >
          {say(t, notice)}
        </p>
      ) : null}
      {error ? (
        <div
          role="alert"
          className="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/25 dark:bg-red-500/10 dark:text-red-400"
        >
          {/* Put there anew by each failed read, to be said again in the same words. */}
          <span key={failedReads} className="min-w-0 break-words">
            <ErrorIcon className="mr-1.5 align-[-0.15em]" />
            {say(t, error)}
          </span>
          <button
            type="button"
            aria-disabled={loading}
            onClick={() => void retry()}
            className={`ui-button ui-focus-ring min-h-11 shrink-0 ${WAITING}`}
          >
            {t('common.retry')}
          </button>
        </div>
      ) : null}
      {!configured ? <p className="pb-3 text-sm text-secondary">{t('ssh.unconfigured')}</p> : null}
      {loading && servers.length === 0 ? (
        <p role="status" className="border-t border-border py-3 text-sm text-muted">
          {t('common.loading')}
        </p>
      ) : servers.length === 0 && configured && !error ? (
        <p className="border-t border-border py-3 text-sm text-secondary">{t('ssh.empty')}</p>
      ) : null}
      <ul>
        {servers.map((server) => (
          <li
            key={server.id}
            className="flex flex-col justify-center gap-3 border-t border-border py-3 lg:flex-row lg:items-center"
          >
            <div className="flex min-w-0 flex-1 items-start gap-3 sm:gap-4">
              <ServerIcon />
              <div className="min-w-0">
                <h3 className="flex flex-wrap items-center gap-2 text-sm font-semibold text-foreground">
                  {server.name}
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                      server.status === 'ready'
                        ? 'bg-emerald-50 text-status-success dark:bg-emerald-500/10'
                        : 'bg-amber-50 text-amber-700 dark:bg-amber-500/10 dark:text-amber-300'
                    }`}
                  >
                    {t(statusLabel(server))}
                  </span>
                </h3>
                <p className="mt-1 break-words font-mono text-xs text-secondary">
                  {server.username}@{server.address}:{server.port}
                  {server.pinned_address && server.pinned_address !== server.address
                    ? ` (${server.pinned_address})`
                    : ''}
                </p>
                {server.description ? (
                  <p className="mt-1 break-words text-sm text-secondary">{server.description}</p>
                ) : null}
                {server.last_check_message ? (
                  <p className="mt-1 break-words text-sm text-amber-700 dark:text-amber-400">
                    {server.last_check_message}
                  </p>
                ) : null}
              </div>
            </div>
            <div className="flex min-w-0 shrink-0 flex-wrap items-center gap-2 lg:justify-end">
              {confirming === server.id ? (
                // Asked in place: focus comes to Cancel, which the question names.
                <div
                  role="group"
                  aria-labelledby={confirmPrompt}
                  className="flex flex-col gap-2 lg:max-w-sm"
                >
                  <p id={confirmPrompt} className="text-sm text-foreground">
                    {t('ssh.deleteConfirm', { name: server.name })}
                  </p>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      aria-disabled={busy === server.id}
                      onClick={() => void remove(server)}
                      className={`ui-button ui-button-secondary min-h-11 text-status-error hover:bg-red-50 dark:hover:bg-red-500/10 ${WAITING}`}
                    >
                      {t('ssh.delete')}
                    </button>
                    <button
                      type="button"
                      data-focus={`cancel:${server.id}`}
                      aria-disabled={busy === server.id}
                      onClick={() => {
                        if (busy === server.id) return;
                        setConfirming(null);
                        setRefocus([`manage:${server.id}`]);
                      }}
                      className={`${ACTION} ${WAITING}`}
                    >
                      {t('ssh.cancel')}
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <button
                    type="button"
                    // Named for its server, as Manage is: every row has both.
                    aria-label={`${server.pending_public_key ? t('ssh.testNewKey') : t('ssh.check')} ${server.name}`}
                    data-focus={`check:${server.id}`}
                    aria-disabled={busy === server.id}
                    onClick={() => {
                      if (busy !== server.id) setChecking(server);
                    }}
                    className={`${ACTION} ${WAITING}`}
                  >
                    {server.pending_public_key ? t('ssh.testNewKey') : t('ssh.check')}
                  </button>
                  <ServerActionsMenu
                    // Named for its server: every row has a Manage button.
                    label={`${t('ssh.manage')} ${server.name}`}
                    manageLabel={t('ssh.manage')}
                    editLabel={t('ssh.edit')}
                    rotateLabel={t('ssh.rotate')}
                    deleteLabel={t('ssh.delete')}
                    busy={busy === server.id}
                    onEdit={() => setEditing(server)}
                    onRotate={() => void rotate(server)}
                    onDelete={() => {
                      setConfirming(server.id);
                      setRefocus([`cancel:${server.id}`]);
                    }}
                    focusName={`manage:${server.id}`}
                  />
                </>
              )}
            </div>
          </li>
        ))}
      </ul>
      {editing ? (
        <SshServerDialog
          server={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={(server, created) => {
            replace(server);
            setEditing(null);
            if (created || server.status !== 'ready') setChecking(server);
          }}
        />
      ) : null}
      {checking ? (
        <SshCheckDialog
          server={checking}
          onClose={() => setChecking(null)}
          onChanged={replace}
          refresh={async () => (await load())?.find((row) => row.id === checking.id)}
        />
      ) : null}
    </section>
  );
}
