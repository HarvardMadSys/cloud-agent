'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { RowMenu } from '@/components/ui/RowMenu';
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
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import {
  SettingsGroup,
  SettingsRow,
  SettingsSection,
  StatusText,
  type StatusTone,
} from '@/components/features/settings/layout';

const COARSE = '[@media(pointer:coarse)]:min-h-11';
const ACTION = `ui-button ui-button-secondary min-h-8 ${COARSE}`;
const QUIET = `ui-button ui-button-ghost min-h-8 ${COARSE}`;

function status(server: SshServerApi): { label: TranslationKey; tone: StatusTone } {
  if (server.status === 'ready') return { label: 'ssh.statusReady', tone: 'success' };
  // The control plane clears the error once a check passes or the address changes.
  return server.last_check_error
    ? { label: 'ssh.statusFailed', tone: 'error' }
    : { label: 'ssh.statusPending', tone: 'neutral' };
}

function Messages({
  notice,
  error,
  errorKey,
  configured,
  loading,
  onRetry,
}: {
  notice: Message | null;
  error: Message | null;
  /** Changes with each failed read: the error is put there anew, to be said again. */
  errorKey: number;
  configured: boolean;
  loading: boolean;
  onRetry: () => void;
}) {
  const t = useT();
  return (
    <>
      {notice ? (
        <p role="status" className="mt-3 break-words text-[13px] leading-5 text-foreground/80">
          {say(t, notice)}
        </p>
      ) : null}
      {error ? (
        <ErrorText
          as="div"
          role="alert"
          className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] leading-5"
        >
          <span key={errorKey} className="min-w-0 break-words">
            {say(t, error)}
          </span>
          <button
            type="button"
            aria-disabled={loading}
            onClick={onRetry}
            className={`${QUIET} shrink-0 ${WAITING}`}
          >
            {t('common.retry')}
          </button>
        </ErrorText>
      ) : null}
      {!configured ? (
        <p className="mt-3 text-[13px] leading-5 text-secondary">{t('ssh.unconfigured')}</p>
      ) : null}
    </>
  );
}

/** The SSH connections page of Settings. */
export function SshServersSection() {
  const t = useT();
  const [servers, setServers] = useState<SshServerApi[]>([]);
  const [configured, setConfigured] = useState(true);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<Message | null>(null);
  const [notice, setNotice] = useState<Message | null>(null);
  const [editing, setEditing] = useState<SshServerApi | 'new' | null>(null);
  const [checking, setChecking] = useState<SshServerApi | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const latest = useRef(0);
  // A button can go with what it did. `refocus` names, by `data-focus`, the buttons to focus once
  // the rows are drawn: the first that can take it does, else Add server. Focus the owner moved
  // elsewhere meanwhile stays.
  const heading = useRef<HTMLHeadingElement>(null);
  const section = useRef<HTMLDivElement>(null);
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
  // An error stays on screen while the servers are read again, its Retry holding focus. Once they
  // are read the alert goes and the page's heading takes focus.
  const [toHeading, setToHeading] = useState(false);
  const [failedReads, setFailedReads] = useState(0);
  useEffect(() => {
    if (!toHeading) return;
    setToHeading(false);
    const active = document.activeElement;
    if (!active || active === document.body) heading.current?.focus();
  }, [toHeading]);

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
        // With neither a known code nor words of its own, say the section's sentence, not
        // getErrorMessage's generic English one.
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
    <SettingsPage
      title={t('settings.ssh')}
      description={t('ssh.description')}
      headingRef={heading}
      action={
        <button
          ref={addButton}
          type="button"
          disabled={!configured || loading}
          onClick={() => setEditing('new')}
          className={ACTION}
        >
          {t('ssh.add')}
        </button>
      }
    >
      <div ref={section} role="region" aria-label={t('settings.ssh')}>
        <SettingsSection description={t('ssh.risk')}>
          <Messages
            notice={notice}
            error={error}
            errorKey={failedReads}
            configured={configured}
            loading={loading}
            onRetry={() => void retry()}
          />
          {loading && servers.length === 0 ? (
            <SettingsGroup>
              <SettingsRow description={<span role="status">{t('common.loading')}</span>} />
            </SettingsGroup>
          ) : servers.length === 0 && configured && !error ? (
            <SettingsGroup>
              <SettingsRow description={t('ssh.empty')} />
            </SettingsGroup>
          ) : null}
          {servers.length > 0 ? (
            <SettingsGroup as="ul">
              {servers.map((server) => {
                const state = status(server);
                return (
                  <SettingsRow
                    as="li"
                    key={server.id}
                    mono
                    title={server.name}
                    description={
                      <>
                        <span className="block font-mono">
                          {server.username}@{server.address}:{server.port}
                          {server.pinned_address && server.pinned_address !== server.address
                            ? ` (${server.pinned_address})`
                            : ''}
                        </span>
                        {server.description ? (
                          <span className="block">{server.description}</span>
                        ) : null}
                        {server.last_check_message ? (
                          <span
                            className={`block ${server.last_check_error ? 'text-status-error' : ''}`}
                          >
                            {server.last_check_message}
                          </span>
                        ) : null}
                      </>
                    }
                    details={
                      confirming === server.id ? (
                        // Asked in place: focus comes to Cancel, which the question names.
                        <div
                          role="group"
                          aria-labelledby={confirmPrompt}
                          className="flex flex-wrap items-center gap-2 border-t border-border/60 pt-3"
                        >
                          <p
                            id={confirmPrompt}
                            className="mr-auto min-w-0 flex-[1_1_16rem] text-[13px] leading-5 text-foreground"
                          >
                            {t('ssh.deleteConfirm', { name: server.name })}
                          </p>
                          <button
                            type="button"
                            data-focus={`cancel:${server.id}`}
                            aria-disabled={busy === server.id}
                            onClick={() => {
                              if (busy === server.id) return;
                              setConfirming(null);
                              setRefocus([`manage:${server.id}`]);
                            }}
                            className={`${QUIET} ${WAITING}`}
                          >
                            {t('ssh.cancel')}
                          </button>
                          <button
                            type="button"
                            aria-disabled={busy === server.id}
                            onClick={() => void remove(server)}
                            className={`${ACTION} text-status-error ${WAITING}`}
                          >
                            {t('ssh.delete')}
                          </button>
                        </div>
                      ) : undefined
                    }
                  >
                    <StatusText tone={state.tone}>{t(state.label)}</StatusText>
                    {confirming === server.id ? null : (
                      <>
                        <button
                          type="button"
                          // Every row has the same two buttons, so each is named for its server.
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
                        <RowMenu
                          label={`${t('ssh.manage')} ${server.name}`}
                          width={192}
                          focusName={`manage:${server.id}`}
                          items={[
                            { label: t('ssh.edit'), onSelect: () => setEditing(server) },
                            {
                              label: t('ssh.rotate'),
                              disabled: busy === server.id,
                              onSelect: () => void rotate(server),
                            },
                            {
                              label: t('ssh.delete'),
                              destructive: true,
                              onSelect: () => {
                                setConfirming(server.id);
                                setRefocus([`cancel:${server.id}`]);
                              },
                            },
                          ]}
                        />
                      </>
                    )}
                  </SettingsRow>
                );
              })}
            </SettingsGroup>
          ) : null}
        </SettingsSection>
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
      </div>
    </SettingsPage>
  );
}
