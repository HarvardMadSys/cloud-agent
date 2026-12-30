'use client';

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useLocale, useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { ConfirmInline } from '@/components/ui/ConfirmInline';
import {
  MENU_ACTIONS,
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { SettingsPage } from '@/components/ui/SettingsPage';
import { integrations } from '@/components/features/agents/accountReads';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/ui/SettingsRows';
import { StatusText } from '@/components/ui/StatusText';
import { disconnectAgentIntegration, disconnectGitHubAccount } from '@/lib/api/agents';
import type { AgentIntegrationProvider, AgentIntegrationProviderApi } from '@/lib/api/agents';
import type { Locale } from '@/lib/i18n/locales';
import { cachedListFormat } from '@/lib/intlCache';
import {
  failure,
  say,
  type Message,
  type TranslationKey,
  type Translator,
} from '@/lib/i18n/translate';
import { usePoll } from '@/lib/usePoll';
import { forgetComposerConfig } from '@/components/features/agents/composer/keptComposerConfig';
import { repositoriesUrl } from '@/components/features/agents/githubAccess';
import { forgetAgentConfig } from '@/components/features/agents/lastAgentConfig';
import { SOURCE_CONTROL_RECHECK_MS } from '@/components/features/agents/sourceControlRecovery';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { Bone } from '@/components/ui/Bone';
import { buttonClass } from '@/components/ui/Button';
import { GitHubMark, MoreIcon } from '@/components/ui/icons';
import '@/lib/i18n/dictionaries/integrations';
import '@/lib/i18n/dictionaries/settings';
import { IconButton } from '@/components/ui/IconButton';

const PROVIDERS: AgentIntegrationProvider[] = ['github', 'gitlab'];

/**
 * How soon to look again while GitHub is still listing the repositories. Not as soon as New task:
 * each look asks GitLab for its projects too.
 */
const READING_RECHECK_MS = 10_000;

/**
 * How long the links of an answer are followed: the authorization each one starts is refused after
 * ten minutes (`OAUTH_STATE_TTL` in the backend's `source_control.py`).
 */
const LINKS_LAST_MS = 8 * 60_000;

/** What `disconnecting` holds while the whole GitHub connection is going. */
const GITHUB_ACCOUNT = 'github-account';

/** Shown but not offered: GitLab's OAuth works, but agent jobs and merge requests on it do not. */
const COMING_SOON: AgentIntegrationProvider[] = ['gitlab'];

const PROVIDER_COPY: Record<
  AgentIntegrationProvider,
  /** `description` is what the row says while the provider is not connected. */
  { name: string; description: TranslationKey }
> = {
  github: { name: 'GitHub', description: 'integrations.notConnected' },
  gitlab: { name: 'GitLab', description: 'integrations.gitlabDescription' },
};

function emptyProvider(provider: AgentIntegrationProvider): AgentIntegrationProviderApi {
  return {
    provider,
    configured: false,
    connected: false,
    connect_url: null,
    manage_url: null,
    capabilities: [],
    accounts: [],
    repositories: [],
    error: null,
    error_code: null,
    reconnect_reason: null,
    repositories_reading: false,
    withheld: [],
    load_status: 'unconfigured',
  };
}

function ProviderIcon({ provider }: { provider: AgentIntegrationProvider }) {
  return provider === 'github' ? (
    <GitHubMark />
  ) : (
    // GitLab's logo, from its own icon library (gitlab-org/gitlab-svgs).
    <svg className="h-4 w-4 shrink-0" viewBox="0 0 25 24" aria-hidden="true">
      <path
        fill="#E24329"
        d="m24.507 9.5-.034-.09L21.082.562a.896.896 0 0 0-1.694.091l-2.29 7.01H7.825L5.535.653a.898.898 0 0 0-1.694-.09L.451 9.411.416 9.5a6.297 6.297 0 0 0 2.09 7.278l.012.01.03.022 5.16 3.867 2.56 1.935 1.554 1.176a1.051 1.051 0 0 0 1.268 0l1.555-1.176 2.56-1.935 5.197-3.89.014-.01A6.297 6.297 0 0 0 24.507 9.5Z"
      />
      <path
        fill="#FC6D26"
        d="m24.507 9.5-.034-.09a11.44 11.44 0 0 0-4.56 2.051l-7.447 5.632 4.742 3.584 5.197-3.89.014-.01A6.297 6.297 0 0 0 24.507 9.5Z"
      />
      <path
        fill="#FCA326"
        d="m7.707 20.677 2.56 1.935 1.555 1.176a1.051 1.051 0 0 0 1.268 0l1.555-1.176 2.56-1.935-4.743-3.584-4.755 3.584Z"
      />
      <path
        fill="#FC6D26"
        d="M5.01 11.461a11.43 11.43 0 0 0-4.56-2.05L.416 9.5a6.297 6.297 0 0 0 2.09 7.278l.012.01.03.022 5.16 3.867 4.745-3.584-7.444-5.632Z"
      />
    </svg>
  );
}

function connectedDescription(
  provider: AgentIntegrationProviderApi,
  t: Translator,
  locale: Locale,
): string {
  const accounts = cachedListFormat(locale, 'conjunctionNarrow', {
    type: 'conjunction',
    style: 'narrow',
  }).format(provider.accounts.map((account) => account.label).filter(Boolean));
  const repositoryCount = provider.repositories.length;

  if (provider.error_code === 'reconnect') {
    const { name } = PROVIDER_COPY[provider.provider];
    return provider.reconnect_reason === 'address_changed'
      ? t('integrations.addressChanged', { name })
      : t('integrations.accessEnded', { name });
  }

  // The connection is intact but unusable right now, so do not say "Connected" with no
  // repositories, which reads as access that was lost.
  if (provider.load_status === 'unavailable') {
    return accounts || t('integrations.statusUnavailable');
  }

  const repositories = t(
    repositoryCount === 1 ? 'integrations.repositories.one' : 'integrations.repositories.other',
    { count: repositoryCount },
  );
  return [
    accounts ? t('integrations.connectedAs', { accounts }) : t('integrations.connected'),
    repositoryCount > 0 ? repositories : '',
    provider.error_code === 'unreachable'
      ? t('integrations.unreachable', { name: PROVIDER_COPY[provider.provider].name })
      : '',
    provider.repositories_reading ? t('integrations.reading') : '',
    provider.provider === 'gitlab' ? t('integrations.gitlabDiscoveryOnly') : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

const WITHHELD: Record<AgentIntegrationProviderApi['withheld'][number]['reason'], TranslationKey> =
  {
    single_sign_on: 'integrations.withheld.singleSignOn',
    ip_allow_list: 'integrations.withheld.ipAllowList',
    app_suspended: 'integrations.withheld.appSuspended',
  };

/** Why repositories are missing although GitHub answered, and what the user can do. */
function withheldDetails(
  integration: AgentIntegrationProviderApi,
  linksOld: boolean,
  t: Translator,
) {
  const { withheld } = integration;
  if (!withheld?.length) return undefined;
  const signsOn = withheld.some(({ reason }) => reason === 'single_sign_on');
  return (
    <div className="space-y-3 border-t border-border/60 pt-3 text-[13px] leading-5">
      {withheld.map(({ organization, reason, sign_on_url: signOnUrl }) => (
        <div key={organization ?? ''} className="flex flex-wrap items-center gap-x-3 gap-y-2">
          <p className="min-w-0 flex-1 basis-64 break-words text-secondary">
            {organization
              ? t(WITHHELD[reason], { organization })
              : t('integrations.withheld.unnamed')}
          </p>
          {organization && signOnUrl ? (
            <a
              href={signOnUrl}
              target="_blank"
              rel="noreferrer"
              className={buttonClass('secondary')}
            >
              {t('integrations.withheld.signIn', { organization })}
            </a>
          ) : null}
        </div>
      ))}
      {signsOn && integration.connect_url && !linksOld ? (
        <a href={integration.connect_url} className={buttonClass('secondary')}>
          {t('integrations.reauthorize', { name: PROVIDER_COPY[integration.provider].name })}
        </a>
      ) : null}
    </div>
  );
}

function disconnectedAction(integration: AgentIntegrationProviderApi, t: Translator) {
  // Before `configured`: "Admin setup required" would read as "ask someone and you can have it".
  if (COMING_SOON.includes(integration.provider)) {
    return <StatusText>{t('integrations.comingSoon')}</StatusText>;
  }
  // Also before `configured`, which is false while the App is unavailable too.
  if (integration.load_status === 'unavailable') {
    return <StatusText tone="warning">{t('integrations.temporarilyUnavailable')}</StatusText>;
  }
  if (!integration.configured) {
    return <StatusText>{t('integrations.adminSetup')}</StatusText>;
  }
  return integration.connect_url ? (
    <a href={integration.connect_url} className={buttonClass('secondary')}>
      {t('integrations.connect')}
      <svg className="h-3.5 w-3.5" viewBox="0 0 20 20" fill="none" aria-hidden="true">
        <path
          d="M7 13 13 7m0 0H8m5 0v5"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </a>
  ) : (
    <StatusText tone="warning">{t('integrations.temporarilyUnavailable')}</StatusText>
  );
}

function ProviderActions({
  integration,
  disconnecting,
  onDisconnect,
}: {
  integration: AgentIntegrationProviderApi;
  disconnecting: string | null;
  onDisconnect: (connectionId: string, label: string) => void;
}) {
  const t = useT();
  const copy = PROVIDER_COPY[integration.provider];
  const [open, setOpen] = useState(false);
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 6, width: 224, maxWidth: 280, preferredHeight: 120, maxHeight: 320 },
  });

  // After the hooks, so the row can turn connected without remounting.
  if (!integration.connected) return disconnectedAction(integration, t);

  const choose = (action: () => void) => {
    setOpen(false);
    action();
    trigger.current?.focus();
  };

  // GitHub has one way out: removing one installation would last only until the next connection.
  const disconnectable =
    integration.provider === 'github'
      ? [{ id: GITHUB_ACCOUNT, label: copy.name }]
      : integration.accounts;
  const manageLabel = t('integrations.manageProvider', { name: copy.name });
  const configureUrl = integration.manage_url ? repositoriesUrl(integration) : null;
  return (
    <>
      {integration.error_code === 'reconnect' && integration.connect_url ? (
        <a href={integration.connect_url} className={buttonClass('secondary')}>
          {t('integrations.reauthorize', { name: copy.name })}
        </a>
      ) : integration.load_status === 'unavailable' || integration.error_code ? (
        <StatusText tone="warning">{t('integrations.temporarilyUnavailable')}</StatusText>
      ) : (
        <StatusText tone="success">{t('integrations.connected')}</StatusText>
      )}
      {/* Out of the menu: it is the one way to add repositories. */}
      {configureUrl ? (
        <a href={configureUrl} className={buttonClass('secondary')}>
          {t('integrations.configureRepositories')}
        </a>
      ) : null}
      <IconButton
        ref={trigger}
        label={manageLabel}
        title={manageLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={popup.triggerKeyDown}
      >
        <MoreIcon />
      </IconButton>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={manageLabel}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-56 max-w-[calc(100vw-3rem)]`}
          onKeyDown={popup.onKeyDown}
        >
          {integration.provider !== 'github' && integration.connect_url ? (
            <a
              role="menuitem"
              tabIndex={-1}
              href={integration.connect_url}
              className={MENU_ROW}
              onClick={() => setOpen(false)}
            >
              {t('integrations.reauthorize', { name: copy.name })}
            </a>
          ) : null}
          {disconnectable.map(({ id: connectionId, label }) => (
            <button
              key={connectionId}
              type="button"
              role="menuitem"
              tabIndex={-1}
              disabled={disconnecting === connectionId}
              onClick={() => choose(() => onDisconnect(connectionId, label))}
              className={disconnecting === connectionId ? MENU_ROW : MENU_ROW_DESTRUCTIVE}
            >
              {t(
                disconnecting === connectionId
                  ? 'integrations.disconnecting'
                  : 'integrations.disconnectAccount',
                { name: label },
              )}
            </button>
          ))}
        </div>
      ) : null}
    </>
  );
}

export function IntegrationsView({
  connectedProvider,
}: {
  connectedProvider?: AgentIntegrationProvider | null;
}) {
  const { t, locale } = useLocale();
  const account = useSignedInAccount();
  const [kept] = useState(() => integrations.last(account));
  const [providers, setProviders] = useState<AgentIntegrationProviderApi[]>(kept?.providers ?? []);
  const [loading, setLoading] = useState(kept === null);
  // What is kept from too long ago is shown without its links until it is read again.
  const [linksOld, setLinksOld] = useState(
    () => kept !== null && integrations.age(account) > LINKS_LAST_MS,
  );
  // `reload`: reading the page failed, so offer to read again. A failed disconnect is retried from
  // its confirmation instead.
  const [error, setError] = useState<{ message: Message; reload: boolean } | null>(null);
  const [notice, setNotice] = useState<Message | null>(null);
  const [disconnecting, setDisconnecting] = useState<string | null>(null);
  // The disconnect waiting to be confirmed; `id` is `GITHUB_ACCOUNT` for the whole GitHub
  // connection.
  const [confirming, setConfirming] = useState<{
    provider: AgentIntegrationProvider;
    id: string;
    label: string;
  } | null>(null);
  const connectedNoticeChecked = useRef(false);
  // Only the most recently sent request's answer may land: a re-check sent before a disconnect
  // could put the removed account back.
  const latestLoad = useRef(0);

  // `quiet` is the background re-check below: it shows no skeleton and no error. `opening` is the
  // read as the page opens, behind the last answer where there is one.
  const load = useCallback(
    async ({ quiet = false, opening = false }: { quiet?: boolean; opening?: boolean } = {}) => {
      const request = ++latestLoad.current;
      if (!quiet && !opening) {
        setLoading(true);
        setError(null);
      }
      try {
        const response = await (opening
          ? integrations.read(account)
          : integrations.reread(account));
        if (request !== latestLoad.current) return;
        setProviders(response.providers);
        setLinksOld(false);
        if (!connectedNoticeChecked.current && connectedProvider) {
          connectedNoticeChecked.current = true;
          const verified = response.providers.find(
            (provider) => provider.provider === connectedProvider && provider.connected,
          );
          if (verified) {
            const name = PROVIDER_COPY[connectedProvider].name;
            setNotice({ key: 'integrations.connectedNotice', vars: { name } });
          }
        }
      } catch (cause: unknown) {
        if (!quiet && request === latestLoad.current) {
          setError({ message: failure(cause, 'integrations.loadFailed'), reload: true });
        }
      } finally {
        // The latest request ends the loading state, quiet or not, for the load it superseded too.
        if (request === latestLoad.current) setLoading(false);
      }
    },
    [account, connectedProvider],
  );

  useEffect(() => {
    void load({ opening: true });
  }, [load]);

  // Look again until a provider that could not be reached answers. The control plane also reloads a
  // GitHub App that failed to load, but does not retry GitLab.
  const lookAgain = providers.some(
    (provider) =>
      provider.error_code === 'unreachable' ||
      (provider.provider === 'github' && provider.load_status === 'unavailable'),
  );
  const reading = providers.some((provider) => provider.repositories_reading);
  const recheckMs = reading ? READING_RECHECK_MS : lookAgain ? SOURCE_CONTROL_RECHECK_MS : null;
  // Not over a disconnect, whose answer a look sent after it would turn away.
  usePoll(() => load({ quiet: true }), disconnecting === null ? recheckMs : null);

  const providersByName = new Map(providers.map((provider) => [provider.provider, provider]));

  async function disconnectGitHub() {
    setDisconnecting(GITHUB_ACCOUNT);
    setError(null);
    setNotice(null);
    const elsewhere = providersByName.get('github')?.reconnect_reason === 'address_changed';
    // The answer is the page's whole state; a check already on its way must not land on top of it.
    const request = ++latestLoad.current;
    try {
      const response = await disconnectGitHubAccount();
      forgetComposerConfig();
      forgetAgentConfig(account);
      if (request === latestLoad.current) {
        setProviders(response.providers);
        setLinksOld(false);
        integrations.keep(account, response);
      }
      setConfirming((current) => (current?.id === GITHUB_ACCOUNT ? null : current));
      setNotice({
        // GitHub is not asked to withdraw what was authorized at another address.
        key: elsewhere ? 'integrations.disconnectedHereNotice' : 'integrations.disconnectedNotice',
        vars: { name: PROVIDER_COPY.github.name },
      });
    } catch (cause: unknown) {
      setError({
        message: failure(cause, 'integrations.disconnectFailed', {
          name: PROVIDER_COPY.github.name,
        }),
        reload: false,
      });
    } finally {
      setDisconnecting(null);
      if (request === latestLoad.current) setLoading(false);
    }
  }

  async function disconnect(
    provider: AgentIntegrationProvider,
    connectionId: string,
    label: string,
  ) {
    setDisconnecting(connectionId);
    setError(null);
    setNotice(null);
    try {
      await disconnectAgentIntegration(provider, connectionId);
      forgetComposerConfig();
      forgetAgentConfig(account);
      setConfirming((current) => (current?.id === connectionId ? null : current));
      setNotice({ key: 'integrations.disconnectedNotice', vars: { name: label } });
      await load();
    } catch (cause: unknown) {
      setError({
        message: failure(cause, 'integrations.disconnectIntegrationFailed'),
        reload: false,
      });
    } finally {
      setDisconnecting(null);
    }
  }

  return (
    <SettingsPage title={t('settings.integrations')}>
      {notice ? (
        <p role="status" className="mt-6 break-words text-[13px] leading-5 text-secondary">
          {say(t, notice)}
        </p>
      ) : null}
      {error ? (
        <RetryNotice
          className="mt-6 text-[13px] leading-5"
          message={say(t, error.message)}
          onRetry={error.reload ? () => void load() : undefined}
        />
      ) : null}

      <SettingsSection id="source-control-heading" title={t('integrations.sourceControl')}>
        <SettingsGroup as="ul">
          {PROVIDERS.map((provider) => {
            const foundIntegration = providersByName.get(provider);
            const integration = foundIntegration ?? emptyProvider(provider);
            const statusUnavailable = Boolean(error && !foundIntegration);
            const copy = PROVIDER_COPY[provider];
            return (
              <SettingsRow
                as="li"
                key={provider}
                title={
                  <span className="inline-flex items-center gap-2">
                    <ProviderIcon provider={provider} />
                    {copy.name}
                  </span>
                }
                description={
                  loading
                    ? t('integrations.loadingStatus')
                    : statusUnavailable
                      ? t('integrations.statusUnavailable')
                      : (!integration.error_code && integration.error) ||
                        (integration.connected
                          ? connectedDescription(integration, t, locale)
                          : t(copy.description))
                }
                details={
                  confirming?.provider === provider ? (
                    <ConfirmInline
                      className="border-t border-border/60 pt-3"
                      title={t('integrations.disconnectConfirm', { name: confirming.label })}
                      confirmLabel={t('integrations.disconnect')}
                      cancelLabel={t('integrations.cancel')}
                      busy={disconnecting !== null}
                      onConfirm={() =>
                        void (confirming.id === GITHUB_ACCOUNT
                          ? disconnectGitHub()
                          : disconnect(provider, confirming.id, confirming.label))
                      }
                      onCancel={() => setConfirming(null)}
                    />
                  ) : (
                    withheldDetails(integration, linksOld, t)
                  )
                }
              >
                {linksOld && error ? null : loading || linksOld ? (
                  <Bone
                    className="h-5 w-20"
                    aria-label={t('integrations.loadingProvider', { name: copy.name })}
                  />
                ) : statusUnavailable ? (
                  <StatusText>{t('integrations.unavailable')}</StatusText>
                ) : (
                  <ProviderActions
                    integration={integration}
                    disconnecting={disconnecting}
                    onDisconnect={(connectionId, label) =>
                      setConfirming({ provider, id: connectionId, label })
                    }
                  />
                )}
              </SettingsRow>
            );
          })}
        </SettingsGroup>
      </SettingsSection>
    </SettingsPage>
  );
}
