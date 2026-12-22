'use client';

import { useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { useLocale } from '@/components/providers/LocaleProvider';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import type { AgentRunnerHostPool } from '@/lib/api/admin';
import { getAgentRunnerHosts, setAgentHostSettings, setAgentRuntimeVersion } from '@/lib/api/admin';
import type { ArchiveBucketRefusal, SandboxArchiveSettings } from '@/lib/api/adminArchiveSettings';
import type { AgentAdminSettings } from '@/lib/api/adminSettings';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import {
  archiveBucketRefusal,
  getSandboxArchiveSettings,
  updateSandboxArchiveSettings,
} from '@/lib/api/adminArchiveSettings';
import { getErrorMessage } from '@/lib/utils/errors';

import AgentVersions, { agentName } from './AgentVersions';
import {
  ApplicationSettingsCategory,
  ApplicationSettingsFeedback,
  RefreshSettingsButton,
  categoryTabId,
  useApplicationSettings,
  type ApplicationSettingsState,
} from './ApplicationSettings';
import GitHubAppSetupCard, { GITHUB_APP_CATEGORY } from './GitHubAppSetupCard';
import { ProvidedModelsPanel } from './ProvidedModels';
import type { ReviewOutcome } from './ReviewChangesDialog';
import SandboxDefaults from './SandboxDefaults';
import { AdminTokensPanel } from './AdminTokens';
import ComputeSettings from './ComputeSettings';
import SandboxArchiveSettingsCard from './SandboxArchiveSettings';
import { SettingsSearch } from './SettingsSearchPanel';
import { useRuntimeUpgrades } from './useRuntimeUpgrades';
import { useRuntimeVersions } from './useRuntimeVersions';
import { HOSTED_CATEGORIES, requestedSettingsTab } from './settingsOrganization';
import { orderSettingsTabs } from './settingsSections';
import { SettingsSectionHeader, SettingsSectionNav } from './SettingsSectionNav';
import {
  buildSettingsSearchItems,
  providedModelsSearchItem,
  type SettingsSearchItem,
} from './settingsSearchIndex';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import type { NamedHost } from '../hosts/HostSettings';
import { runtimeMenu, serverInventory } from '../hosts/format';
import { accessDenied, AdminRequired } from '../shared';

const OTHER_SETTINGS_TABS = [
  { id: 'compute', label: 'Compute' },
  { id: 'sandbox', label: 'Sandbox' },
  { id: 'versions', label: 'Agent versions' },
  { id: 'admin-tokens', label: 'Admin tokens' },
] as const;

/** The tabs whose own settings this page saves. */
type SaveTab = 'versions' | 'sandbox';

/** A message about a save, with the tab it was made on. */
type TabMessage = { tab: SaveTab; message: string };

/**
 * A refused save. One with `bucket` refused a change of the archive bucket,
 * which is set once: the archive card says it beside the bucket, and the tab
 * does not say it again.
 */
type Refusal = TabMessage & { bucket?: ArchiveBucketRefusal };

/**
 * What a save is about, on its tab: a sandbox setting, the archive card or an
 * agent's version. Each keeps the last refusal of its own save.
 */
function saveSubject(tab: SaveTab, item: string): string {
  return `${tab}:${item}`;
}

/** The archive card's save, which a refused bucket change answers. */
const ARCHIVE_SAVE = saveSubject('sandbox', 'archive');

/**
 * Why the server refused the last save of each setting, card or agent on
 * `tab`, but for a refused bucket change, which the archive card says.
 */
function refusalsOn(tab: string, refusals: Record<string, Refusal>): [string, string][] {
  return Object.entries(refusals).flatMap(([subject, refusal]) =>
    refusal.tab === tab && !refusal.bucket ? [[subject, refusal.message]] : [],
  );
}

/** The refusal a failed save on `tab` leaves; `bucketRefused` finds a refused bucket change. */
function refusalOf(
  tab: SaveTab,
  cause: unknown,
  bucketRefused?: (cause: unknown) => ArchiveBucketRefusal | null,
): Refusal {
  const bucket = bucketRefused?.(cause);
  return bucket
    ? { tab, message: bucket.message, bucket }
    : { tab, message: getErrorMessage(cause) };
}

/** The refused bucket change the archive card says beside the bucket, if any. */
function bucketRefusalIn(refusals: Record<string, Refusal>): ArchiveBucketRefusal | null {
  return refusals[ARCHIVE_SAVE]?.bucket ?? null;
}

/**
 * `refusals` once the archive settings read are `settings`: a refused bucket
 * change made at another revision goes, since the card's draft is then stale
 * or reloaded.
 */
function withArchiveSettings(
  refusals: Record<string, Refusal>,
  settings: SandboxArchiveSettings | null,
): Record<string, Refusal> {
  const refused = refusals[ARCHIVE_SAVE]?.bucket;
  if (!refused || refused.revision === settings?.revision) return refusals;
  const { [ARCHIVE_SAVE]: _answered, ...others } = refusals;
  return others;
}

const ADMINS_ONLY = 'Settings are visible to admins only.';

const ALERT_CLASS =
  'mt-6 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 dark:border-red-500/25 dark:bg-red-500/10 dark:text-red-400';

export default function AdminSettingsPage() {
  const { state } = useAuth();
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) {
    return <AdminRequired message={ADMINS_ONLY} />;
  }
  return (
    <Suspense>
      <SettingsView key={state.user?.id ?? 'admin'} />
    </Suspense>
  );
}

/** The saved agent package registry, which the version menus are read from. */
function savedRegistry(settings: AgentAdminSettings | null): string {
  return String(settings?.values.runtime_registry_url ?? '');
}

/** The application settings categories `tab` shows beside its own cards. */
function hostedCategories(settings: ApplicationSettingsState, tab: string): string[] {
  return [...HOSTED_CATEGORIES]
    .filter(([category, place]) => place.tab === tab && settings.groups.has(category))
    .map(([category]) => category);
}

/**
 * The application settings a tab shows beside its own cards: their groups, as
 * cards like the tab's own, with what the last read or save said above them.
 */
function HostedApplicationSettings({
  settings,
  tab,
  selected,
}: {
  settings: ApplicationSettingsState;
  tab: string;
  selected: boolean;
}) {
  const hosted = hostedCategories(settings, tab);
  if (hosted.length === 0) return null;
  return (
    <div>
      <ApplicationSettingsFeedback settings={settings} />
      {hosted.map((category) => (
        <ApplicationSettingsCategory
          key={category}
          settings={settings}
          category={category}
          active={selected}
          showHeading={false}
        />
      ))}
    </div>
  );
}

/** Opens every collapsed section around a search result, so it can take focus. */
function openEnclosingDetails(target: HTMLElement) {
  let details = target.closest('details');
  while (details) {
    details.open = true;
    details = details.parentElement?.closest('details') ?? null;
  }
}

function SettingsView() {
  const { locale, t } = useLocale();
  // The page is English; the Models tab is in the administrator's language.
  const modelsLang = LOCALE_HTML_LANG[locale];
  const queryTab = useSearchParams().get('tab');
  const content = useRef<HTMLDivElement>(null);
  const [searchTarget, setSearchTarget] = useState<string | null>(null);
  const tabButtons = useRef<(HTMLButtonElement | null)[]>([]);
  const focusedTab = useRef<HTMLButtonElement | null>(null);
  const [pool, setPool] = useState<AgentRunnerHostPool | null>(null);
  const [archiveSettings, setArchiveSettings] = useState<SandboxArchiveSettings | null>(null);
  const [archiveEditorReset, setArchiveEditorReset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [denied, setDenied] = useState(false);
  // A failed read of the Sandbox and Agent versions settings. Retry reads again.
  const [loadError, setLoadError] = useState<string | null>(null);
  // Why the server refused each setting's, card's or agent's last save, shown
  // on its tab until its own next save or until Cancel discards the draft it
  // answered. Reading again, or saving something else, does not answer it;
  // only a refused bucket change goes when the archive settings are read at
  // another revision.
  const [refusals, setRefusals] = useState<Record<string, Refusal>>({});
  // What the last save did, shown on the tab it was made on.
  const [notice, setNotice] = useState<TabMessage | null>(null);
  const mounted = useRef(true);
  const writing = useRef(false);
  const revoked = useRef(false);
  const request = useRef<AbortController | null>(null);
  const sequence = useRef(0);

  const selectUrlTab = useCallback((tab: string) => {
    const url = new URL(window.location.href);
    if (tab === 'application') url.searchParams.delete('tab');
    else url.searchParams.set('tab', tab);
    window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
  }, []);
  const revealCategory = useCallback(
    (category: string) =>
      selectUrlTab(HOSTED_CATEGORIES.get(category)?.tab ?? categoryTabId(category)),
    [selectUrlTab],
  );

  /** Whether `cause` says admin access is gone; then nothing is read or shown any more. */
  const revokedBy = useCallback((cause: unknown) => {
    if (!accessDenied(cause)) return false;
    revoked.current = true;
    request.current?.abort();
    sequence.current += 1;
    setPool(null);
    setArchiveSettings(null);
    setNotice(null);
    setLoadError(null);
    setRefusals({});
    setDenied(true);
    return true;
  }, []);

  const fail = useCallback(
    (cause: unknown) => {
      if (!revokedBy(cause)) setLoadError(getErrorMessage(cause));
    },
    [revokedBy],
  );

  const applicationSettings = useApplicationSettings({
    onAccessDenied: fail,
    onRevealCategory: revealCategory,
    enabled: !denied,
  });
  const applicationCategories = [...applicationSettings.groups.keys()].filter(
    (category) => !HOSTED_CATEGORIES.has(category),
  );
  const categoryTabs = applicationCategories.length
    ? applicationCategories.map((category) => ({ id: categoryTabId(category), label: category }))
    : [{ id: 'application', label: 'Application' }];
  // Every tab in the order the navigation shows them, which the arrow keys follow.
  const settingsTabs = orderSettingsTabs([
    ...categoryTabs,
    ...OTHER_SETTINGS_TABS,
    // The models this deployment provides, in the administrator's language.
    {
      id: 'models',
      label: t('adminModels.tab'),
      description: t('adminModels.section'),
      lang: modelsLang,
    },
  ]);
  // Preserve a requested category in the URL while its definitions are loading.
  // Missing or unknown tabs display the first available category. An earlier
  // link's key, such as `application-Accounts`, names the tab by its key now.
  const requestedTab = requestedSettingsTab(
    queryTab,
    settingsTabs.map(({ id }) => id),
  );
  // Without a requested tab, open the first application settings tab, never a
  // tab such as Models that reads the server when it is shown.
  const firstApplicationTab = settingsTabs.find(({ id }) =>
    categoryTabs.some((tab) => tab.id === id),
  )!;
  const selectedTab =
    settingsTabs.find(({ id }) => id === requestedTab)?.id ?? firstApplicationTab.id;
  const activeCategory = applicationCategories.find(
    (category) => categoryTabId(category) === selectedTab,
  );
  const showApplication = selectedTab === 'application' || activeCategory !== undefined;
  const selectedTabIndex = settingsTabs.findIndex(({ id }) => id === selectedTab);
  // A tab that shows application settings, its own or hosted, can read them again.
  const showsApplicationSettings =
    showApplication || hostedCategories(applicationSettings, selectedTab).length > 0;

  useLayoutEffect(() => {
    if (focusedTab.current && !focusedTab.current.isConnected) {
      tabButtons.current[selectedTabIndex]?.focus();
    }
  });

  // Once an earlier link's tab is open, the address bar gives its key now.
  useEffect(() => {
    if (queryTab !== requestedTab && selectedTab === requestedTab) selectUrlTab(selectedTab);
  }, [queryTab, requestedTab, selectedTab, selectUrlTab]);

  const selectTab = (tab: string) => {
    setSearchTarget(null);
    const category = applicationCategories.find((name) => categoryTabId(name) === tab);
    if (category) applicationSettings.selectCategory(category);
    selectUrlTab(tab);
  };

  const load = useCallback(async () => {
    if (writing.current || revoked.current) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const current = ++sequence.current;
    try {
      const [nextPool, nextArchiveSettings] = await Promise.all([
        getAgentRunnerHosts(controller.signal),
        getSandboxArchiveSettings(controller.signal),
      ]);
      if (!mounted.current || controller.signal.aborted || current !== sequence.current) return;
      setPool(nextPool);
      setArchiveSettings(nextArchiveSettings);
      setRefusals((current) => withArchiveSettings(current, nextArchiveSettings));
      setLoadError(null);
    } catch (cause) {
      if (!mounted.current || controller.signal.aborted || current !== sequence.current) return;
      fail(cause);
    } finally {
      if (mounted.current && current === sequence.current) setLoading(false);
    }
  }, [fail]);

  const updates = useRuntimeUpgrades({
    enabled: !denied && selectedTab === 'versions',
    onAccessDenied: fail,
    // Finishing switches new chats over, which the version menu shows.
    onUpdated: () => void load(),
  });
  // Saving the package registry changes whom an update waits for: read that
  // now rather than at the next poll. The first revision is the page loading.
  const settingsRevision = applicationSettings.snapshot?.revision;
  const seenRevision = useRef(settingsRevision);
  const reloadUpdates = updates.reload;
  useEffect(() => {
    if (seenRevision.current === undefined || seenRevision.current === settingsRevision) {
      seenRevision.current = settingsRevision;
      return;
    }
    seenRevision.current = settingsRevision;
    if (selectedTab === 'versions') void reloadUpdates();
  }, [settingsRevision, selectedTab, reloadUpdates]);
  const releases = useRuntimeVersions({
    runtimes: updates.items?.map((item) => item.runtime) ?? [],
    enabled: !denied && selectedTab === 'versions',
    onAccessDenied: fail,
    registry: savedRegistry(applicationSettings.snapshot),
  });

  useEffect(() => {
    mounted.current = true;
    void load();
    const timer = setInterval(() => {
      if (!document.hidden) void load();
    }, 30_000);
    return () => {
      mounted.current = false;
      request.current?.abort();
      clearInterval(timer);
    };
  }, [load]);

  /**
   * Stops saying why `subject`'s last save was refused, once it is saved
   * again or its draft is discarded.
   */
  const forgetRefusal = (subject: string) =>
    setRefusals(({ [subject]: _answered, ...others }) => others);

  /**
   * Save one reviewed change made on `tab`. The outcome goes back to the
   * review that asked, which closes once saved and says a refusal otherwise;
   * the tab also keeps saying the refusal until the next save of `item`, or
   * until Cancel discards the draft it answered.
   */
  const save = async <Result,>(
    tab: SaveTab,
    item: string,
    action: () => Promise<Result>,
    apply: (next: Result) => void,
    message: string | null,
    // Finds a refused bucket change, which the archive card says itself.
    bucketRefused?: (cause: unknown) => ArchiveBucketRefusal | null,
  ): Promise<ReviewOutcome> => {
    if (writing.current || revoked.current) return { saved: false };
    writing.current = true;
    setBusy(true);
    const subject = saveSubject(tab, item);
    forgetRefusal(subject);
    setNotice(null);
    // A poll started before a save must never restore the old value afterwards.
    request.current?.abort();
    sequence.current += 1;
    try {
      const next = await action();
      if (!mounted.current) return { saved: false };
      apply(next);
      setNotice(message === null ? null : { tab, message });
      return { saved: true };
    } catch (cause) {
      if (!mounted.current || revokedBy(cause)) return { saved: false };
      const refusal = refusalOf(tab, cause, bucketRefused);
      setRefusals((current) => ({ ...current, [subject]: refusal }));
      return { saved: false, refusal: refusal.message };
    } finally {
      writing.current = false;
      if (mounted.current) setBusy(false);
    }
  };

  const servers: NamedHost[] = serverInventory(
    pool?.hosts ?? [],
    pool?.execution_profile ?? 'untrusted-kata-v1',
  ).flatMap(({ name, host }) => (host && host.status !== 'disabled' ? [{ name, host }] : []));
  const definitions = pool?.host_setting_definitions ?? [];
  const showHostStatus = selectedTab === 'versions' || selectedTab === 'sandbox';
  const tabRefusals = refusalsOn(selectedTab, refusals);
  const versionMenu = runtimeMenu(servers.map(({ host }) => host));
  const searchItems = [
    ...buildSettingsSearchItems({
      snapshot: applicationSettings.snapshot,
      hostDefinitions: definitions,
      runtimes: [
        ...new Set([
          ...versionMenu.map(([runtime]) => runtime),
          ...Object.keys(pool?.runtime_versions ?? {}),
        ]),
      ],
      archiveAvailable: archiveSettings !== null,
      isSettingVisible: applicationSettings.isSettingVisible,
    }),
    providedModelsSearchItem(t, modelsLang),
  ];

  const selectSearchResult = (item: SettingsSearchItem) => {
    if (item.applicationKey) {
      setSearchTarget(null);
      applicationSettings.revealSetting(item.applicationKey);
    } else {
      selectTab(item.tab);
      setSearchTarget(item.targetId);
    }
  };

  useEffect(() => {
    if (!searchTarget || !content.current || denied) return;
    const root = content.current;
    const focusTarget = () => {
      const target = document.getElementById(searchTarget);
      if (!target || !root.contains(target) || target.closest('[hidden]')) return false;
      openEnclosingDetails(target);
      let control = target.matches('input, select, textarea, button, [tabindex]')
        ? target
        : target.querySelector<HTMLElement>('input, select, textarea, button');
      if (control?.matches(':disabled')) {
        control = control.closest<HTMLElement>('label, form') ?? target;
        control.tabIndex = -1;
      }
      (control ?? target).focus();
      target.scrollIntoView?.({ block: 'center' });
      setSearchTarget(null);
      return true;
    };
    if (focusTarget()) return;
    // The Compute tab's fields arrive after its first visit; retain the target while loading.
    const observer = new MutationObserver(() => {
      if (focusTarget()) observer.disconnect();
    });
    observer.observe(root, { childList: true, subtree: true });
    return () => observer.disconnect();
  }, [searchTarget, selectedTab, denied]);

  if (denied) return <AdminRequired message={ADMINS_ONLY} />;

  return (
    <div ref={content} lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <AdminPageHeader
          section="Settings"
          description="Configure the workspace, its integrations, and the servers its agents run on."
          details="Each setting change is reviewed before it is saved, and applies to the whole deployment. Accounts, SSH keys, Server setup, provided models and the GitHub App are saved when you add or change them."
        />
        <AdminNavigation current="settings" />
        {/* Search comes first on narrow screens; on wide ones it heads the content. */}
        <div className="lg:grid lg:grid-cols-[12rem_minmax(0,1fr)] lg:items-start lg:gap-x-8">
          <div className="min-w-0 lg:col-start-2 lg:row-start-1">
            <SettingsSearch
              items={searchItems}
              loading={loading || applicationSettings.loading}
              onInteract={() => setSearchTarget(null)}
              onSelect={selectSearchResult}
            />
          </div>
          <div className="lg:sticky lg:top-6 lg:col-start-1 lg:row-span-2 lg:row-start-1">
            <SettingsSectionNav
              tabs={settingsTabs}
              selected={selectedTab}
              onSelect={selectTab}
              tabButtons={tabButtons}
              focusedTab={focusedTab}
            />
          </div>
          <div className="min-w-0 lg:col-start-2 lg:row-start-2">
            <SettingsSectionHeader
              tab={settingsTabs[selectedTabIndex]}
              action={
                showsApplicationSettings ? (
                  <RefreshSettingsButton settings={applicationSettings} />
                ) : undefined
              }
            />
            {showHostStatus && loadError && (
              <div
                role="alert"
                className={`${ALERT_CLASS} flex items-center justify-between gap-4`}
              >
                <span>{loadError}</span>
                <button
                  type="button"
                  onClick={() => void load()}
                  disabled={busy}
                  className="shrink-0 font-medium underline disabled:opacity-40"
                >
                  Retry
                </button>
              </div>
            )}
            {tabRefusals.map(([subject, refusal]) => (
              <p key={subject} role="alert" className={`${ALERT_CLASS} break-words`}>
                {refusal}
              </p>
            ))}
            {notice?.tab === selectedTab && (
              <p role="status" className="mt-6 text-sm text-gray-600 dark:text-gray-300">
                {notice.message}
              </p>
            )}
            {showHostStatus && loading && (
              <p role="status" className="mt-8 text-sm text-gray-500 dark:text-gray-400">
                Loading settings…
              </p>
            )}
            {/* Keep inactive panels mounted so switching tabs preserves unsaved edits. */}
            <div
              role={applicationCategories.length ? undefined : 'tabpanel'}
              id={applicationCategories.length ? undefined : 'admin-settings-panel-application'}
              aria-labelledby={
                applicationCategories.length ? undefined : 'admin-settings-tab-application'
              }
              hidden={!showApplication}
              tabIndex={applicationCategories.length ? undefined : 0}
            >
              <ApplicationSettingsFeedback settings={applicationSettings} />
              {applicationCategories.map((category) => {
                const id = categoryTabId(category);
                return (
                  <div
                    key={category}
                    role="tabpanel"
                    id={`admin-settings-panel-${id}`}
                    aria-labelledby={`admin-settings-tab-${id}`}
                    hidden={selectedTab !== id}
                    tabIndex={0}
                  >
                    {category === GITHUB_APP_CATEGORY && (
                      <GitHubAppSetupCard snapshot={applicationSettings.snapshot} />
                    )}
                    <ApplicationSettingsCategory
                      settings={applicationSettings}
                      category={category}
                      active={selectedTab === id}
                      showHeading={false}
                    />
                  </div>
                );
              })}
              {applicationSettings.snapshot && applicationCategories.length === 0 && (
                <p className="mt-5 rounded-xl bg-surface-muted p-4 text-sm text-muted">
                  No application settings are available.
                </p>
              )}
            </div>
            <div
              role="tabpanel"
              id="admin-settings-panel-versions"
              aria-labelledby="admin-settings-tab-versions"
              hidden={selectedTab !== 'versions'}
              tabIndex={0}
            >
              {pool && (
                <AgentVersions
                  menu={versionMenu}
                  servers={servers}
                  selected={pool.runtime_versions ?? {}}
                  busy={busy}
                  onChange={(runtime, version) =>
                    save(
                      'versions',
                      runtime,
                      () => setAgentRuntimeVersion(runtime, version || null),
                      (next) => {
                        setPool(next);
                        // A version chosen by hand withdraws an update.
                        void updates.reload();
                      },
                      version
                        ? `New ${agentName(runtime)} sandboxes use ${version}. Existing sessions keep their version.`
                        : `New ${agentName(runtime)} sandboxes use each server's default version.`,
                    )
                  }
                  updates={updates.items}
                  registryWaitingOn={updates.waitingOn}
                  updateBusy={updates.busy}
                  updateError={updates.error}
                  onUpdate={updates.update}
                  releases={releases}
                  onRollback={(runtime, version) =>
                    save(
                      'versions',
                      runtime,
                      () => setAgentRuntimeVersion(runtime, version),
                      (next) => {
                        setPool(next);
                        void updates.reload();
                      },
                      `New ${agentName(runtime)} sandboxes use ${version ?? "each server's default version"} again. Existing sessions keep their version.`,
                    )
                  }
                />
              )}
              {/* Where versions come from: set once, so after the versions themselves. */}
              <HostedApplicationSettings
                settings={applicationSettings}
                tab="versions"
                selected={selectedTab === 'versions'}
              />
            </div>
            <div
              role="tabpanel"
              id="admin-settings-panel-sandbox"
              aria-labelledby="admin-settings-tab-sandbox"
              hidden={selectedTab !== 'sandbox'}
              tabIndex={0}
            >
              <HostedApplicationSettings
                settings={applicationSettings}
                tab="sandbox"
                selected={selectedTab === 'sandbox'}
              />
              {pool &&
                (definitions.length > 0 ? (
                  <SandboxDefaults
                    definitions={definitions}
                    values={pool.host_settings}
                    servers={servers}
                    busy={busy}
                    // No notice: each setting's own line says how far a saved
                    // value has reached, and keeps saying it as servers take it up.
                    // A refusal stays until the same section is saved again or
                    // its edit is cancelled.
                    onSave={(changes, section) =>
                      save(
                        'sandbox',
                        `defaults:${section}`,
                        () => setAgentHostSettings(changes),
                        setPool,
                        null,
                      )
                    }
                    onDiscard={(section) =>
                      forgetRefusal(saveSubject('sandbox', `defaults:${section}`))
                    }
                  />
                ) : (
                  <p className="mt-8 text-sm text-gray-500 dark:text-gray-400">
                    No sandbox settings are available.
                  </p>
                ))}
              {archiveSettings && (
                <SandboxArchiveSettingsCard
                  key={archiveEditorReset}
                  settings={archiveSettings}
                  hosts={servers.map(({ host }) => host)}
                  busy={busy}
                  refusal={bucketRefusalIn(refusals)}
                  focusEditOnMount={archiveEditorReset > 0}
                  onSave={(update) =>
                    save(
                      'sandbox',
                      'archive',
                      () => updateSandboxArchiveSettings(update),
                      (next) => {
                        setArchiveSettings(next);
                        // A successful idempotent retry may keep the same DB
                        // revision. Reset the editor explicitly instead of
                        // relying on a revision-key remount.
                        setArchiveEditorReset((current) => current + 1);
                      },
                      update.enabled !== archiveSettings.enabled
                        ? update.enabled
                          ? 'Sandbox archives enabled.'
                          : 'Sandbox archives disabled.'
                        : 'Sandbox archive settings saved.',
                      (cause) => archiveBucketRefusal(cause, update),
                    )
                  }
                  onDiscard={() => forgetRefusal(ARCHIVE_SAVE)}
                />
              )}
            </div>
            <AdminTokensPanel selected={selectedTab === 'admin-tokens'} onAccessDenied={fail} />
            <ProvidedModelsPanel selected={selectedTab === 'models'} onAccessDenied={fail}>
              <HostedApplicationSettings
                settings={applicationSettings}
                tab="models"
                selected={selectedTab === 'models'}
              />
            </ProvidedModelsPanel>
            <div
              role="tabpanel"
              id="admin-settings-panel-compute"
              aria-labelledby="admin-settings-tab-compute"
              hidden={selectedTab !== 'compute'}
              tabIndex={0}
            >
              <ComputeSettings
                selected={selectedTab === 'compute'}
                onAccessDenied={fail}
                hosted={
                  <HostedApplicationSettings
                    settings={applicationSettings}
                    tab="compute"
                    selected={selectedTab === 'compute'}
                  />
                }
              />
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
