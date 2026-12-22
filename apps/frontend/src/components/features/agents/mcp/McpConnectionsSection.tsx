'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useRef, useState } from 'react';
import { McpAddDialog, type McpAddMode } from './McpAddDialog';
import {
  authorizeMcpConnection,
  disconnectMcpConnection,
  listMcpConnections,
  testMcpConnection,
  validateMcpAuthorizationUrl,
  enableMcpOAuth,
  setMcpConnectionEnabled,
  type McpConnectionApi,
  type McpConnectionsApi,
} from '@/lib/api/mcp';
import { describeMcpAuthorizationFailure } from '@/lib/authorizationOutcome';
import { failureText } from '@/lib/utils/errors';
import {
  DisclosureChevron,
  SettingsGroup,
  SettingsRow,
  SettingsSection,
  StatusText,
  Switch,
  type StatusTone,
} from '@/components/features/settings/layout';

interface CapabilityCounts {
  tool_count: number;
  resource_count: number;
  prompt_count: number;
}

function capabilitySummary(counts: CapabilityCounts): string {
  const parts: string[] = [];
  if (counts.tool_count)
    parts.push(`${counts.tool_count} ${counts.tool_count === 1 ? 'tool' : 'tools'}`);
  if (counts.resource_count)
    parts.push(
      `${counts.resource_count} ${counts.resource_count === 1 ? 'resource' : 'resources'}`,
    );
  if (counts.prompt_count)
    parts.push(`${counts.prompt_count} ${counts.prompt_count === 1 ? 'prompt' : 'prompts'}`);
  return parts.join(' · ') || 'No tools discovered';
}

/** What kind of server this is, in the owner's words: never where it is placed. */
function connectionKind(location: string): string {
  return location === 'remote' ? 'Online service' : 'Program';
}

/** The one line under a server's name on its card. */
function cardSummary(connection: McpConnectionApi, active: boolean): string {
  if (active) return capabilitySummary(connection);
  if (connection.location === 'sandbox') {
    return `${connection.argv.join(' ')} · its tools appear once a chat has used it`;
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

const COARSE = '[@media(pointer:coarse)]:min-h-11';
const BUTTON = `ui-button ui-button-secondary min-h-8 ${COARSE}`;
const QUIET = `ui-button ui-button-ghost min-h-8 ${COARSE}`;
const ICON = `ui-icon-button ui-button-ghost ui-ghost-end min-h-8 min-w-8 ${COARSE} [@media(pointer:coarse)]:min-w-11`;

/** What a server is, as plain lines, and the two ways to end or renew its sign-in. */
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
  return (
    <div id={id}>
      <dl className="grid grid-cols-[minmax(0,9rem)_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-[13px] leading-5">
        <dt className="text-secondary">{connection.transport === 'stdio' ? 'Command' : 'URL'}</dt>
        <dd className="break-all font-mono text-foreground">
          {connection.url ?? connection.argv.join(' ')}
        </dd>
        <dt className="text-secondary">Connection</dt>
        <dd className="break-words text-foreground">{connectionKind(connection.location)}</dd>
        {connection.server_name ? (
          <>
            <dt className="text-secondary">Server</dt>
            <dd className="break-words text-foreground">
              {connection.server_name} {connection.server_version}
            </dd>
          </>
        ) : null}
        {connection.protocol_version ? (
          <>
            <dt className="text-secondary">Protocol</dt>
            <dd className="break-words text-foreground">{connection.protocol_version}</dd>
          </>
        ) : null}
        {connection.has_credential ? (
          <>
            <dt className="text-secondary">Credential stored</dt>
            <dd className="break-words text-foreground">
              {connection.account_label ?? connection.secret_hint}
            </dd>
          </>
        ) : null}
      </dl>
      {connection.status !== 'disabled' ? (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {connection.auth_kind === 'oauth' && connection.has_credential ? (
            <button type="button" disabled={busy} onClick={onSignIn} className={QUIET}>
              Sign in again
            </button>
          ) : null}
          <button
            type="button"
            disabled={busy}
            onClick={onDisconnect}
            className={`${QUIET} text-status-error`}
          >
            Disconnect
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** A server list with one next action, automatic discovery, and optional details. */
export function McpConnectionsSection({
  authorizationResult,
}: {
  authorizationResult?: McpAuthorizationResult;
}) {
  const [data, setData] = useState<McpConnectionsApi | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<Set<number>>(new Set());
  const [adding, setAdding] = useState<McpAddMode | null>(null);
  const [clientIdFor, setClientIdFor] = useState<{
    id: number;
    message: string;
    redirectUri?: string | null;
  } | null>(null);
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [opened, setOpened] = useState<Set<number>>(new Set());
  const authorizationNoticeChecked = useRef(false);

  const load = useCallback(async () => {
    const response = await listMcpConnections();
    setData(response);
    return response;
  }, []);

  const check = useCallback(
    async (connections: McpConnectionApi[]) => {
      setBusy(new Set(connections.map((connection) => connection.id)));
      setError(null);
      setNotice(null);
      try {
        const results = await Promise.allSettled(
          connections.map(async (connection) => {
            const result = await testMcpConnection(connection.id);
            return { connection, result };
          }),
        );
        let authorizationNeeded: McpConnectionApi | null = null;
        const failures: string[] = [];
        const connected: string[] = [];
        for (let index = 0; index < results.length; index++) {
          const outcome = results[index];
          if (outcome.status === 'rejected') {
            failures.push(
              `${connections[index].label}: ${failureText(outcome.reason, 'Could not connect. Try again.')}`,
            );
          } else if (outcome.value.result.ok) {
            // A program starts with a chat, so only a chat can list its tools.
            connected.push(
              outcome.value.connection.location === 'sandbox'
                ? `${outcome.value.connection.label}: ${outcome.value.result.message}`
                : `${outcome.value.connection.label} connected. ${capabilitySummary(outcome.value.result)}.`,
            );
          } else {
            if (
              connections.length === 1 &&
              outcome.value.connection.auth_kind === 'none' &&
              outcome.value.result.error_kind === 'needs_authorization'
            ) {
              authorizationNeeded = outcome.value.connection;
            }
            failures.push(`${outcome.value.connection.label}: ${outcome.value.result.message}`);
          }
        }
        if (connected.length) setNotice(connected.join(' '));
        if (failures.length) setError(failures.join(' '));
        await load();
        return authorizationNeeded;
      } catch (cause: unknown) {
        setError(failureText(cause, 'Could not refresh your servers.'));
      } finally {
        setBusy(new Set());
      }
    },
    [load],
  );

  useEffect(() => {
    let cancelled = false;
    void load()
      .then(async (response) => {
        if (cancelled || !authorizationResult || authorizationNoticeChecked.current) return;
        authorizationNoticeChecked.current = true;
        if (!authorizationResult.ok) {
          setError(describeMcpAuthorizationFailure(authorizationResult.message));
          return;
        }
        const connection = response.connections.find(
          (item) => String(item.id) === authorizationResult.connectionId && item.has_credential,
        );
        if (connection) await check([connection]);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(failureText(cause, 'Could not load your servers.'));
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
    setError(null);
    setNotice(null);
    try {
      // The user explicitly chose Sign in after discovering that this URL
      // needs OAuth. Do not change static-token connections on their behalf.
      if (connection.auth_kind === 'none') await enableMcpOAuth(connection);
      const result = suppliedClientSecret
        ? await authorizeMcpConnection(connection.id, suppliedClientId, suppliedClientSecret)
        : await authorizeMcpConnection(connection.id, suppliedClientId);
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
        setNotice(result.message || `${connection.label} signed in.`);
      }
      await load();
    } catch (cause: unknown) {
      setError(failureText(cause, 'Could not start sign-in.'));
      // A successful auth-kind update may precede a failed discovery request.
      // Refresh its revision so a retry does not use the stale config fence.
      await load().catch(() => undefined);
    } finally {
      setBusy(new Set());
    }
  }

  async function added(connections: McpConnectionApi[]) {
    setAdding(null);
    setData((current) => ({
      connections: [
        ...connections,
        ...(current?.connections ?? []).filter(
          (existing) => !connections.some((connection) => connection.id === existing.id),
        ),
      ],
      templates: current?.templates ?? [],
    }));
    if (
      connections.length === 1 &&
      connections[0].auth_kind === 'oauth' &&
      !connections[0].has_credential
    ) {
      await authorize(connections[0]);
    } else {
      const authorizationNeeded = await check(connections);
      if (authorizationNeeded) await authorize(authorizationNeeded);
    }
  }

  async function disconnect(connection: McpConnectionApi) {
    if (
      !globalThis.confirm(
        `Disconnect ${connection.label}? Agents can no longer use it, and its stored credential is cleared.`,
      )
    )
      return;
    setBusy(new Set([connection.id]));
    setError(null);
    setNotice(null);
    try {
      await disconnectMcpConnection(connection.id);
      if (clientIdFor?.id === connection.id) {
        setClientIdFor(null);
        setClientSecret('');
      }
      setNotice(`${connection.label} disconnected.`);
      await load();
    } catch (cause: unknown) {
      setError(failureText(cause, 'Could not disconnect the server.'));
    } finally {
      setBusy(new Set());
    }
  }

  async function toggle(connection: McpConnectionApi) {
    setBusy(new Set([connection.id]));
    setError(null);
    setNotice(null);
    const enabled = connection.enabled === false;
    try {
      await setMcpConnectionEnabled(connection.id, enabled);
      await load();
      setNotice(
        enabled
          ? `${connection.label} is enabled. Available tools will appear with your next message.`
          : `${connection.label} is off in all conversations. Your connection is saved.`,
      );
    } catch (cause: unknown) {
      setError(failureText(cause, 'Could not update this server.'));
    } finally {
      setBusy(new Set());
    }
  }

  const connections = data?.connections ?? [];
  return (
    <div lang="en">
      <SettingsSection
        id="mcp-servers-heading"
        title="MCP servers"
        description="Connect once. Enabled servers are available automatically in your tasks."
        action={
          // JSON configuration is a tab of the same dialog.
          <button
            type="button"
            disabled={loading || busy.size > 0}
            onClick={() => setAdding('servers')}
            className={BUTTON}
          >
            Add server
          </button>
        }
      >
        {notice ? (
          <p role="status" className="mt-3 break-words text-[13px] leading-5 text-foreground/80">
            {notice}
          </p>
        ) : null}
        {error ? (
          <ErrorText
            as="div"
            role="alert"
            className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] leading-5"
          >
            <span className="min-w-0 break-words">{error}</span>
            <button
              type="button"
              disabled={busy.size > 0}
              onClick={() => {
                setError(null);
                void load().catch((cause: unknown) =>
                  setError(failureText(cause, 'Could not load your servers.')),
                );
              }}
              className={QUIET}
            >
              Refresh
            </button>
          </ErrorText>
        ) : null}
        <SettingsGroup as="ul">
          {loading && !data ? (
            <SettingsRow as="li" description={<span role="status">Loading servers…</span>} />
          ) : null}
          {!loading && !connections.length ? (
            <SettingsRow
              as="li"
              description={
                <>
                  <span className="block">Your tools, in every task</span>
                  <span className="block">
                    Browse MCP servers or paste an MCP JSON configuration to get started.
                  </span>
                </>
              }
            />
          ) : null}
          {connections.map((connection) => {
            const working = busy.has(connection.id);
            const signIn = needsSignIn(connection) && connection.auth_kind !== 'static';
            const enabled = connection.enabled !== false;
            const active = enabled && connection.status === 'active' && !signIn;
            const state = working
              ? 'Connecting…'
              : !enabled
                ? 'Off'
                : signIn
                  ? 'Sign-in required'
                  : active
                    ? 'Connected'
                    : connection.status === 'disabled'
                      ? 'Disconnected'
                      : connection.status === 'draft'
                        ? 'Ready to connect'
                        : 'Connection failed';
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
                    <span className="block break-all">{cardSummary(connection, active)}</span>
                    {connection.error_detail && !working ? (
                      <ErrorText as="span" className="block">
                        {connection.error_detail}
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
                            void authorize(connection, clientId.trim(), clientSecret || undefined);
                          }}
                        >
                          <p className="break-words text-[13px] leading-5 text-secondary">
                            {form.message}
                          </p>
                          {form.redirectUri ? (
                            <label className="mt-3 block text-[13px] font-medium text-foreground">
                              Register this OAuth redirect URI with your provider
                              <input
                                aria-label="OAuth redirect URI"
                                readOnly
                                value={form.redirectUri}
                                className="ui-input mt-1.5 w-full font-mono text-[13px]"
                              />
                            </label>
                          ) : null}
                          <label
                            className="mt-3 block text-[13px] font-medium text-foreground"
                            htmlFor={`mcp-client-id-${connection.id}`}
                          >
                            OAuth client ID
                          </label>
                          <input
                            id={`mcp-client-id-${connection.id}`}
                            value={clientId}
                            autoComplete="off"
                            disabled={working}
                            onChange={(event) => setClientId(event.target.value)}
                            className="ui-input mt-1.5 w-full"
                          />
                          <label className="mt-3 block text-[13px] font-medium text-foreground">
                            OAuth client secret
                            <input
                              type="password"
                              autoComplete="off"
                              value={clientSecret}
                              onChange={(event) => setClientSecret(event.target.value)}
                              disabled={working}
                              className="ui-input mt-1.5 w-full"
                            />
                          </label>
                          <p className="mt-1.5 text-[13px] leading-5 text-secondary">
                            Required for Slack and Google Drive. Leave blank if your provider uses a
                            public client.
                          </p>
                          <button
                            type="submit"
                            disabled={!clientId.trim() || busy.size > 0}
                            className={`mt-3 ${BUTTON}`}
                          >
                            Continue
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
                <StatusText tone={tone}>{state}</StatusText>
                {/* This button and the switch are marked aria-disabled while a
                    server is checked or switched, not disabled: a browser
                    takes focus from a disabled control, and these are the
                    ones the owner just pressed. */}
                {enabled && connection.status !== 'disabled' ? (
                  <button
                    type="button"
                    aria-disabled={busy.size > 0}
                    onClick={() => {
                      if (busy.size > 0) return;
                      void (signIn ? authorize(connection) : check([connection]));
                    }}
                    className={`${BUTTON} aria-disabled:cursor-not-allowed aria-disabled:opacity-50`}
                  >
                    {working
                      ? 'Connecting…'
                      : signIn
                        ? connection.template === 'github'
                          ? 'Sign in with GitHub'
                          : 'Sign in'
                        : active
                          ? 'Refresh tools'
                          : 'Retry connection'}
                  </button>
                ) : null}
                {connection.status !== 'disabled' ? (
                  <Switch
                    aria-label={`Enable ${connection.label}`}
                    checked={enabled}
                    busy={busy.size > 0}
                    onChange={() => void toggle(connection)}
                  />
                ) : null}
                <button
                  type="button"
                  aria-label={`Server details: ${connection.label}`}
                  title="Server details"
                  aria-expanded={open}
                  aria-controls={open ? detailsId : undefined}
                  onClick={() =>
                    setOpened((current) => {
                      const next = new Set(current);
                      if (!next.delete(connection.id)) next.add(connection.id);
                      return next;
                    })
                  }
                  className={ICON}
                >
                  <DisclosureChevron open={open} />
                </button>
              </SettingsRow>
            );
          })}
        </SettingsGroup>
      </SettingsSection>
      {adding ? (
        <McpAddDialog
          templates={data?.templates ?? []}
          initialMode={adding}
          onClose={() => setAdding(null)}
          onAdded={(connections) => void added(connections)}
        />
      ) : null}
    </div>
  );
}
