'use client';

import { Switch } from '@/components/ui/Switch';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { FormField } from '@/components/ui/FormField';
import { ErrorText } from '@/components/ui/ErrorText';
import { useConfirm } from '@/components/ui/useConfirm';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useSignedInAccount, useT } from '@/components/providers';
import { McpAddDialog } from './McpAddDialog';
import { shownName, type McpAdded } from './McpImportStep';
import { mcpServers } from './keptMcpConnections';
import {
  authorizeMcpConnection,
  disconnectMcpConnection,
  testMcpConnection,
  enableMcpOAuth,
  setMcpConnectionEnabled,
  type McpConnectionApi,
  type McpConnectionsApi,
} from '@/lib/api/mcp';
import { describeMcpAuthorizationFailure } from '@/lib/authorizationOutcome';
import { serviceText } from '@/lib/i18n/mcpServiceText';
import { validateMcpAuthorizationUrl } from '@/lib/mcpSignInUrl';
import { failure, say, type TranslationKey, type Translator } from '@/lib/i18n/translate';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/features/settings/layout';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { Fact, Facts } from '@/components/ui/Facts';
import { StatusText, type StatusTone } from '@/components/ui/StatusText';
import { IconButton } from '@/components/ui/IconButton';
import '@/lib/i18n/dictionaries/mcpServers';

interface CapabilityCounts {
  tool_count: number;
  resource_count: number;
  prompt_count: number;
}

/** Something the section says, worded as it is drawn so that it follows the language on screen. */
type Said = (t: Translator) => string;

function failed(cause: unknown, key: TranslationKey): Said {
  return (t) => say(t, failure(cause, key));
}

function about(connection: McpConnectionApi, message: Said): Said {
  return (t) => t('mcpServers.said', { name: connection.label, message: message(t) });
}

function capabilitySummary(t: Translator, counts: CapabilityCounts): string {
  const { tool_count: tools, resource_count: resources, prompt_count: prompts } = counts;
  const parts: string[] = [];
  if (tools)
    parts.push(t(tools === 1 ? 'mcpServers.toolsOne' : 'mcpServers.tools', { count: tools }));
  if (resources)
    parts.push(
      t(resources === 1 ? 'mcpServers.resourcesOne' : 'mcpServers.resources', { count: resources }),
    );
  if (prompts)
    parts.push(
      t(prompts === 1 ? 'mcpServers.promptsOne' : 'mcpServers.prompts', { count: prompts }),
    );
  return parts.join(' · ') || t('mcpServers.noTools');
}

function cardSummary(t: Translator, connection: McpConnectionApi, active: boolean): string {
  // Until a chat has run a program and listed its tools, it has no server name.
  const unused = connection.location === 'sandbox' && !connection.server_name;
  if (active && !unused) return capabilitySummary(t, connection);
  if (connection.location === 'sandbox') {
    return t('mcpServers.unusedProgram', { command: connection.argv.join(' ') });
  }
  return connection.url ?? connection.argv.join(' ');
}

export interface McpAuthorizationResult {
  ok: boolean;
  connectionId: string | null;
  /** `mcp_message` as the redirect carried it: anyone can write that link. */
  message: string | null;
}

function needsSignIn(connection: McpConnectionApi) {
  return (
    connection.status !== 'disabled' &&
    ((connection.auth_kind === 'oauth' && !connection.has_credential) ||
      connection.error_kind === 'needs_authorization' ||
      connection.error_kind === 'client_registration_required')
  );
}

const BUTTON = 'ui-button ui-button-secondary';
const QUIET = 'ui-button ui-button-ghost';

function ServerDetails({
  id,
  connection,
  busy,
  onSignIn,
  onDisconnect,
}: {
  id: string;
  connection: McpConnectionApi;
  busy: boolean;
  onSignIn: () => void;
  onDisconnect: () => void;
}) {
  const t = useT();
  return (
    <div id={id}>
      <Facts look="plain">
        <Fact
          label={t(
            connection.transport === 'stdio' ? 'mcpServers.fact.command' : 'mcpServers.fact.url',
          )}
        >
          <span className="break-all font-mono">{connection.url ?? connection.argv.join(' ')}</span>
        </Fact>
        {/* In the owner's words: never where it is placed. */}
        <Fact label={t('mcpServers.fact.connection')}>
          {t(
            connection.location === 'remote' ? 'mcpServers.fact.online' : 'mcpServers.fact.program',
          )}
        </Fact>
        {connection.server_name ? (
          <Fact label={t('mcpServers.fact.server')}>
            {connection.server_name} {connection.server_version}
          </Fact>
        ) : null}
        {connection.protocol_version ? (
          <Fact label={t('mcpServers.fact.protocol')}>{connection.protocol_version}</Fact>
        ) : null}
        {connection.has_credential ? (
          <Fact label={t('mcpServers.fact.credential')}>
            {connection.account_label ?? connection.secret_hint}
          </Fact>
        ) : null}
      </Facts>
      {connection.status !== 'disabled' ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {connection.auth_kind === 'oauth' && connection.has_credential ? (
            <button
              type="button"
              aria-disabled={busy}
              onClick={() => {
                if (!busy) onSignIn();
              }}
              className={`${QUIET} ui-button-held`}
            >
              {t('mcpServers.signInAgain')}
            </button>
          ) : null}
          <button
            type="button"
            aria-disabled={busy}
            onClick={() => {
              if (!busy) onDisconnect();
            }}
            className={`${QUIET} ui-button-held text-status-error`}
          >
            {t('mcpServers.disconnect')}
          </button>
        </div>
      ) : null}
    </div>
  );
}

export function McpConnectionsSection({
  authorizationResult,
}: {
  authorizationResult?: McpAuthorizationResult;
}) {
  const t = useT();
  const account = useSignedInAccount();
  const [data, setData] = useState<McpConnectionsApi | null>(() => mcpServers.last(account));
  const [loading, setLoading] = useState(data === null);
  const [errors, setErrors] = useState<Said[]>([]);
  const [notices, setNotices] = useState<Said[]>([]);
  const [busy, setBusy] = useState<Set<number>>(new Set());
  const [adding, setAdding] = useState(false);
  const [clientIdFor, setClientIdFor] = useState<{
    id: number;
    message: string;
    redirectUri?: string | null;
  } | null>(null);
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [opened, setOpened] = useState<Set<number>>(new Set());
  const authorizationNoticeChecked = useRef(false);
  const { confirm, confirmation } = useConfirm({ cancelLabel: t('mcpServers.cancel') });

  // Only the read sent last may land: one from before a change would undo it on screen.
  const latest = useRef(0);
  const load = useCallback(
    async ({ opening = false }: { opening?: boolean } = {}) => {
      const request = ++latest.current;
      const response = await (opening ? mcpServers.read(account) : mcpServers.reread(account));
      if (request === latest.current) setData(response);
      return response;
    },
    [account],
  );

  const check = useCallback(
    async (connections: McpConnectionApi[]) => {
      setBusy(new Set(connections.map((connection) => connection.id)));
      setErrors([]);
      setNotices([]);
      try {
        const results = await Promise.allSettled(
          connections.map(async (connection) => {
            const result = await testMcpConnection(connection.id);
            return { connection, result };
          }),
        );
        let authorizationNeeded: McpConnectionApi | null = null;
        const failures: Said[] = [];
        const connected: Said[] = [];
        for (let index = 0; index < results.length; index++) {
          const outcome = results[index];
          if (outcome.status === 'rejected') {
            failures.push(
              about(connections[index], failed(outcome.reason, 'mcpServers.failed.connect')),
            );
            continue;
          }
          const { connection, result } = outcome.value;
          const answered = about(connection, (t) => serviceText(t, result.message));
          if (result.ok) {
            // A program starts with a chat, so only a chat can list its tools.
            const summary: Said = (t) =>
              t('mcpServers.nowConnected', {
                name: connection.label,
                summary: capabilitySummary(t, result),
              });
            connected.push(connection.location === 'sandbox' ? answered : summary);
          } else {
            if (
              connections.length === 1 &&
              connection.auth_kind === 'none' &&
              result.error_kind === 'needs_authorization'
            ) {
              authorizationNeeded = connection;
            }
            failures.push(answered);
          }
        }
        setNotices(connected);
        setErrors(failures);
        await load();
        return authorizationNeeded;
      } catch (cause: unknown) {
        setErrors([failed(cause, 'mcpServers.failed.refresh')]);
      } finally {
        setBusy(new Set());
      }
    },
    [load],
  );

  useEffect(() => {
    let cancelled = false;
    void load({ opening: true })
      .then(async (response) => {
        if (cancelled || !authorizationResult || authorizationNoticeChecked.current) return;
        authorizationNoticeChecked.current = true;
        if (!authorizationResult.ok) {
          setErrors([(t) => describeMcpAuthorizationFailure(t, authorizationResult.message)]);
          return;
        }
        const connection = response.connections.find(
          (item) => String(item.id) === authorizationResult.connectionId && item.has_credential,
        );
        if (connection) await check([connection]);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setErrors([failed(cause, 'mcpServers.failed.load')]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [load, check, authorizationResult]);

  async function authorize(
    connection: McpConnectionApi,
    suppliedClientId?: string,
    suppliedClientSecret?: string,
  ) {
    setBusy(new Set([connection.id]));
    setErrors([]);
    setNotices([]);
    try {
      // The user chose Sign in after learning that this URL needs OAuth. Static-token connections
      // are not changed on their behalf.
      if (connection.auth_kind === 'none') await enableMcpOAuth(connection);
      const result = await authorizeMcpConnection(
        connection.id,
        suppliedClientId,
        suppliedClientSecret,
      );
      if (result.authorization_url) {
        setClientSecret('');
        window.location.assign(validateMcpAuthorizationUrl(result.authorization_url));
        return;
      }
      if (result.needs_client_id) {
        setClientIdFor({
          id: connection.id,
          message: result.message,
          redirectUri: result.redirect_uri,
        });
        setClientId(suppliedClientId ?? '');
        setClientSecret('');
      } else {
        setClientIdFor(null);
        setClientSecret('');
        setNotices([
          (t) =>
            result.message
              ? serviceText(t, result.message)
              : t('mcpServers.signedIn', { name: connection.label }),
        ]);
      }
      await load();
    } catch (cause: unknown) {
      setErrors([failed(cause, 'mcpServers.failed.signIn')]);
      // A successful auth-kind update may precede a failed discovery request: refresh its revision
      // so a retry does not use the stale one.
      await load().catch(() => undefined);
    } finally {
      setBusy(new Set());
    }
  }

  const added: McpAdded = async (connections, refused = []) => {
    setAdding(false);
    latest.current += 1;
    setData((current) => ({
      connections: [
        ...connections,
        ...(current?.connections ?? []).filter(
          (existing) => !connections.some((connection) => connection.id === existing.id),
        ),
      ],
      templates: current?.templates ?? [],
    }));
    // A sign-in leaves the page, so it waits for the owner where there is a refusal to read.
    const signIn = !refused.length;
    if (
      signIn &&
      connections.length === 1 &&
      connections[0].auth_kind === 'oauth' &&
      !connections[0].has_credential
    ) {
      await authorize(connections[0]);
    } else {
      const authorizationNeeded = await check(connections);
      if (authorizationNeeded && signIn) await authorize(authorizationNeeded);
    }
    // Last, as the check replaces what is shown.
    if (refused.length) {
      const missed = refused.map(
        ({ name, reason }): Said =>
          (t) =>
            t('mcpServers.said', { name: shownName(t, name), message: reason }),
      );
      setErrors((current) => [...missed, ...current]);
    }
  };

  async function disconnect(connection: McpConnectionApi) {
    const yes = await confirm({
      title: t('mcpServers.disconnectTitle'),
      danger: true,
      confirmLabel: t('mcpServers.disconnect'),
      children: t('mcpServers.disconnectConfirm', { name: connection.label }),
    });
    if (!yes) return;
    setBusy(new Set([connection.id]));
    setErrors([]);
    setNotices([]);
    try {
      await disconnectMcpConnection(connection.id);
      if (clientIdFor?.id === connection.id) {
        setClientIdFor(null);
        setClientSecret('');
      }
      setNotices([(t) => t('mcpServers.nowDisconnected', { name: connection.label })]);
      await load();
    } catch (cause: unknown) {
      setErrors([failed(cause, 'mcpServers.failed.disconnect')]);
    } finally {
      setBusy(new Set());
    }
  }

  async function toggle(connection: McpConnectionApi) {
    setBusy(new Set([connection.id]));
    setErrors([]);
    setNotices([]);
    const enabled = connection.enabled === false;
    try {
      await setMcpConnectionEnabled(connection.id, enabled);
      await load();
      setNotices([
        (t) =>
          t(enabled ? 'mcpServers.enabled' : 'mcpServers.disabled', { name: connection.label }),
      ]);
    } catch (cause: unknown) {
      setErrors([failed(cause, 'mcpServers.failed.update')]);
    } finally {
      setBusy(new Set());
    }
  }

  const connections = data?.connections ?? [];
  return (
    <div>
      {confirmation}
      <SettingsSection
        id="mcp-servers-heading"
        title={t('mcpServers.title')}
        about={t('mcpServers.about')}
        action={
          <button
            type="button"
            disabled={loading || busy.size > 0}
            onClick={() => setAdding(true)}
            className={BUTTON}
          >
            {t('mcpServers.add')}
          </button>
        }
      >
        {notices.length ? (
          <p role="status" className="mt-3 break-words text-[13px] leading-5 text-foreground/80">
            {notices.map((said) => said(t)).join(' ')}
          </p>
        ) : null}
        {errors.length ? (
          <RetryNotice
            className="mt-3 text-[13px] leading-5"
            message={errors.map((said) => said(t)).join(' ')}
            label={t('mcpServers.refresh')}
            busy={busy.size > 0}
            onRetry={() => {
              setErrors([]);
              void load().catch((cause: unknown) =>
                setErrors([failed(cause, 'mcpServers.failed.load')]),
              );
            }}
          />
        ) : null}
        <SettingsGroup as="ul" rows={data ? connections.map((connection) => connection.id) : null}>
          {loading && !data ? (
            <SettingsRow
              as="li"
              description={<span role="status">{t('mcpServers.loading')}</span>}
            />
          ) : null}
          {!loading && !connections.length ? (
            <SettingsRow as="li" description={t('mcpServers.empty')} />
          ) : null}
          {connections.map((connection) => {
            const working = busy.has(connection.id);
            const signIn = needsSignIn(connection) && connection.auth_kind !== 'static';
            const enabled = connection.enabled !== false;
            const active = enabled && connection.status === 'active' && !signIn;
            const state: TranslationKey = working
              ? 'mcpServers.state.connecting'
              : !enabled
                ? 'mcpServers.state.off'
                : signIn
                  ? 'mcpServers.state.signIn'
                  : active
                    ? 'mcpServers.state.connected'
                    : connection.status === 'disabled'
                      ? 'mcpServers.state.disconnected'
                      : connection.status === 'draft'
                        ? 'mcpServers.state.ready'
                        : 'mcpServers.state.failed';
            const tone: StatusTone = working
              ? 'warning'
              : !enabled
                ? 'neutral'
                : signIn
                  ? 'warning'
                  : active
                    ? 'success'
                    : connection.status === 'disabled' || connection.status === 'draft'
                      ? 'neutral'
                      : 'error';
            const open = opened.has(connection.id);
            const detailsId = `mcp-details-${connection.id}`;
            const form = clientIdFor?.id === connection.id ? clientIdFor : null;
            return (
              <SettingsRow
                as="li"
                key={connection.id}
                title={connection.label}
                description={
                  <>
                    <span className="block break-all">{cardSummary(t, connection, active)}</span>
                    {connection.error_detail && !working ? (
                      <ErrorText as="span" className="block">
                        {serviceText(t, connection.error_detail)}
                      </ErrorText>
                    ) : null}
                  </>
                }
                details={
                  form || open ? (
                    <div className="space-y-4 border-t border-border/60 pt-3">
                      {form ? (
                        <form
                          className="max-w-lg"
                          onSubmit={(event) => {
                            event.preventDefault();
                            if (busy.size > 0) return;
                            void authorize(connection, clientId.trim(), clientSecret || undefined);
                          }}
                        >
                          <p className="break-words text-[13px] leading-5 text-secondary">
                            {serviceText(t, form.message)}
                          </p>
                          {form.redirectUri ? (
                            <FormField label={t('mcpServers.client.redirect')} className="mt-3">
                              <input
                                aria-label={t('mcpServers.client.redirectName')}
                                readOnly
                                value={form.redirectUri}
                                className="ui-input w-full font-mono"
                              />
                            </FormField>
                          ) : null}
                          <FormField label={t('mcpServers.client.id')} className="mt-3">
                            <input
                              value={clientId}
                              autoComplete="off"
                              disabled={working}
                              onChange={(event) => setClientId(event.target.value)}
                              className="ui-input w-full"
                            />
                          </FormField>
                          <FormField
                            label={t('mcpServers.client.secret')}
                            hint={t('mcpServers.client.secretHint')}
                            className="mt-3"
                          >
                            <input
                              type="password"
                              autoComplete="off"
                              value={clientSecret}
                              onChange={(event) => setClientSecret(event.target.value)}
                              disabled={working}
                              className="ui-input w-full"
                            />
                          </FormField>
                          <button
                            type="submit"
                            disabled={!clientId.trim()}
                            aria-disabled={busy.size > 0}
                            className={`mt-3 ${BUTTON} ui-button-held`}
                          >
                            {t('mcpServers.client.continue')}
                          </button>
                        </form>
                      ) : null}
                      {open ? (
                        <ServerDetails
                          id={detailsId}
                          connection={connection}
                          busy={busy.size > 0}
                          onSignIn={() => void authorize(connection)}
                          onDisconnect={() => void disconnect(connection)}
                        />
                      ) : null}
                    </div>
                  ) : undefined
                }
              >
                <StatusText tone={tone}>{t(state)}</StatusText>
                {enabled && connection.status !== 'disabled' ? (
                  <button
                    type="button"
                    aria-disabled={busy.size > 0}
                    onClick={() => {
                      if (busy.size > 0) return;
                      void (signIn ? authorize(connection) : check([connection]));
                    }}
                    className={`${BUTTON} ui-button-held`}
                  >
                    {t(
                      working
                        ? 'mcpServers.state.connecting'
                        : signIn
                          ? connection.template === 'github'
                            ? 'mcpServers.signInGitHub'
                            : 'mcpServers.signIn'
                          : active
                            ? 'mcpServers.refreshTools'
                            : 'mcpServers.retry',
                    )}
                  </button>
                ) : null}
                {connection.status !== 'disabled' ? (
                  <Switch
                    aria-label={t('mcpServers.enable', { name: connection.label })}
                    checked={enabled}
                    busy={busy.size > 0}
                    onChange={() => void toggle(connection)}
                  />
                ) : null}
                <IconButton
                  label={t('mcpServers.detailsOf', { name: connection.label })}
                  title={t('mcpServers.details')}
                  aria-expanded={open}
                  aria-controls={open ? detailsId : undefined}
                  onClick={() =>
                    setOpened((current) => {
                      const next = new Set(current);
                      if (!next.delete(connection.id)) next.add(connection.id);
                      return next;
                    })
                  }
                  className="ui-ghost-end [--ui-glyph:0.875rem]"
                >
                  <DisclosureChevron open={open} className="text-muted" />
                </IconButton>
              </SettingsRow>
            );
          })}
        </SettingsGroup>
      </SettingsSection>
      {adding ? (
        <McpAddDialog
          templates={data?.templates ?? []}
          onClose={() => setAdding(false)}
          onAdded={added}
        />
      ) : null}
    </div>
  );
}
