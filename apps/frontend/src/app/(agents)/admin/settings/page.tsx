'use client';

import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useLocale } from '@/components/providers/LocaleProvider';
import type { AgentRunnerHostPool } from '@/lib/api/admin';
import { setAgentHostSettings, setAgentRuntimeVersion } from '@/lib/api/admin';
import type { ArchiveBucketRefusal, SandboxArchiveSettings } from '@/lib/api/adminArchiveSettings';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { archiveBucketRefusal, updateSandboxArchiveSettings } from '@/lib/api/adminArchiveSettings';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';
import { ErrorText } from '@/components/ui/ErrorText';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageHeader } from '@/components/ui/PageHeader';

import AgentVersions, { agentName } from './AgentVersions';
import {
  ApplicationSettingsCategory,
  ApplicationSettingsFeedback,
  RefreshSettingsButton,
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
import {
  EXPECTED_CATEGORIES,
  HOSTED_CATEGORIES,
  applicationCategoryTab,
  categoryTabKey,
} from './settingsOrganization';
import { orderSettingsTabs } from './settingsSections';
import { SettingsSectionHeader, SettingsSectionNav } from './SettingsSectionNav';
import {
  buildSettingsSearchItems,
  providedModelsSearchItem,
  type SettingsSearchItem,
} from './settingsSearchIndex';
import {
  NOTICE,
  NOTICE_MUTED,
  SETTING_GROUP,
  SETTINGS_COLUMNS,
  SETTINGS_CONTENT,
} from './settingRows';
import { AdminNavigation } from '../AdminNavigation';
import { useAgainAfterChange } from '../adminKept';
import { ADMIN_PAGE } from '../adminPage';
import { runnerPool } from '../reads/servers';
import { archiveSettings as archiveSettingsRead } from '../reads/settings';
import type { NamedHost } from '../hosts/HostSettings';
import { runtimeMenu, serverInventory } from '../hosts/format';
import { Below, GroupOutline, Outlined } from '../outlines';
import { accessDenied, AdminRequired } from '../shared';

const OTHER_SETTINGS_TABS = [
  { id: 'compute', label: 'Compute' },
  { id: 'sandbox', label: 'Sandbox' },
  { id: 'versions', label: 'Agent versions' },
  { id: 'admin-tokens', label: 'Admin tokens' },
] as const;

/** The tabs an address may ask for before the settings are read. */
const EXPECTED_TABS = new Set<string | null>([
  null,
  'models',
  ...OTHER_SETTINGS_TABS.map(({ id }) => id),
  ...EXPECTED_CATEGORIES.map(categoryTabKey),
]);

type SaveTab = 'versions' | 'sandbox';

type TabMessage = { tab: SaveTab; message: string };

/**
 * One with `bucket` refused a change of the archive bucket, which the archive card says beside the
 * bucket, not the tab.
 */
type Refusal = TabMessage & { bucket: ArchiveBucketRefusal | null };

/**
 * A sandbox setting, the archive card or an agent's version: each keeps the last refusal of its own
 * save.
 */
function saveSubject(tab: SaveTab, item: string): string {
  return `${tab}:${item}`;
}

const ARCHIVE_SAVE = saveSubject('sandbox', 'archive');

/**
 * A refused bucket change made at another revision goes, since the card's draft is then stale or
 * reloaded.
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

export default function AdminSettingsPage() {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied) return <AdminRequired message="Settings are visible to admins only." />;
  return <SettingsView onDenied={onDenied} />;
}

function hostedCategories(settings: ApplicationSettingsState, tab: string): string[] {
  return [...HOSTED_CATEGORIES]
    .filter(([category, place]) => place.tab === tab && settings.groups.has(category))
    .map(([category]) => category);
}

/**
 * The categories with a tab of their own. Until the settings are read, those every registry has
 * stand for them. An address that asks for another waits on one Application tab, since only the
 * answer can say what it is.
 */
function categoriesShown(
  { snapshot, groups }: ApplicationSettingsState,
  queryTab: string | null,
): readonly string[] {
  if (!snapshot && EXPECTED_TABS.has(queryTab)) return EXPECTED_CATEGORIES;
  return [...groups.keys()].filter((category) => !HOSTED_CATEGORIES.has(category));
}

/** Another page may have read the settings already: a read that is under way then hides nothing. */
const isUnread = ({ loading, snapshot }: ApplicationSettingsState) => loading && !snapshot;

/** Whether a tab with its own cards shows application settings too, or will once they are read. */
function hostsApplicationSettings(settings: ApplicationSettingsState, tab: string): boolean {
  if (settings.snapshot) return hostedCategories(settings, tab).length > 0;
  return [...HOSTED_CATEGORIES.values()].some((place) => place.tab === tab);
}

/** Where a tab's own cards go, while they are read. */
function CardsLoading({ when }: { when: boolean }) {
  if (!when) return null;
  return <LoadingLine className={NOTICE}>Loading settings…</LoadingLine>;
}

/** The application settings a tab shows beside its own cards. */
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
    <div className={SETTING_GROUP}>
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

function openEnclosingDetails(target: HTMLElement) {
  let details = target.closest('details');
  while (details) {
    details.open = true;
    details = details.parentElement?.closest('details') ?? null;
  }
}

/** What the last visit read of the servers and the archives, shown until it is read again. */
function useKeptServerSettings() {
  const account = useSignedInAccount();
  const [kept] = useState(() => {
    const servers = runnerPool.last(account);
    const archive = archiveSettingsRead.last(account);
    if (!servers || !archive) return { pool: null, archive: null };
    return { pool: servers.pool, archive: archive.settings };
  });
  return { account, kept };
}

/** Unmounted once a read or a save says admin access is gone, which stops every poll. */
function SettingsView({ onDenied }: { onDenied: () => void }) {
  const { locale, t } = useLocale();
  // The page is English; the Models tab is in the administrator's language.
  const modelsLang = LOCALE_HTML_LANG[locale];
  const queryTab = useSearchParams().get('tab');
  const content = useRef<HTMLDivElement>(null);
  const [searchTarget, setSearchTarget] = useState<string | null>(null);
  const sectionNav = useRef<HTMLElement>(null);
  const focusedTab = useRef<HTMLElement | null>(null);
  const { account, kept } = useKeptServerSettings();
  const [pool, setPool] = useState<AgentRunnerHostPool | null>(kept.pool);
  const [archiveSettings, setArchiveSettings] = useState<SandboxArchiveSettings | null>(
    kept.archive,
  );
  const [archiveEditorReset, setArchiveEditorReset] = useState(0);
  const [loading, setLoading] = useState(kept.pool === null);
  const [busy, setBusy] = useState(false);
  // A failed read of the Sandbox and Agent versions settings.
  const [loadError, setLoadError] = useState<string | null>(null);
  // Kept until the same item's next save, or until Cancel discards the draft it answered; reading
  // again or saving something else does not answer it.
  const [refusals, setRefusals] = useState<Record<string, Refusal>>({});
  const [notice, setNotice] = useState<TabMessage | null>(null);
  const mounted = useMountedRef();
  const writing = useRef(false);
  /** The last read sent, or the last save: an earlier read may hold what was there before it. */
  const latest = useRef(0);

  const selectUrlTab = useCallback((tab: string) => {
    const url = new URL(window.location.href);
    if (tab === 'application') url.searchParams.delete('tab');
    else url.searchParams.set('tab', tab);
    window.history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
  }, []);
  const revealCategory = useCallback(
    (category: string) => selectUrlTab(applicationCategoryTab(category)),
    [selectUrlTab],
  );

  const fail = useCallback(
    (cause: unknown) => {
      if (accessDenied(cause)) onDenied();
      else setLoadError(getErrorMessage(cause));
    },
    [onDenied],
  );

  const applicationSettings = useApplicationSettings({
    onAccessDenied: fail,
    onRevealCategory: revealCategory,
  });
  const applicationCategories = categoriesShown(applicationSettings, queryTab);
  const categoryTabs = applicationCategories.length
    ? applicationCategories.map((category) => ({ id: categoryTabKey(category), label: category }))
    : [{ id: 'application', label: 'Application' }];
  const settingsTabs = orderSettingsTabs([
    ...categoryTabs,
    ...OTHER_SETTINGS_TABS,
    {
      id: 'models',
      label: t('adminModels.tab'),
      description: t('adminModels.section'),
      lang: modelsLang,
    },
  ]);
  // Never a tab such as Models that reads the server when it is shown.
  const firstApplicationTab = settingsTabs.find(({ id }) =>
    categoryTabs.some((tab) => tab.id === id),
  )!;
  // The requested tab stays in the URL while its definitions load; a missing or unknown one shows
  // the first category.
  const selectedTab = settingsTabs.find(({ id }) => id === queryTab)?.id ?? firstApplicationTab.id;
  const activeCategory = applicationCategories.find(
    (category) => categoryTabKey(category) === selectedTab,
  );
  const showApplication = selectedTab === 'application' || activeCategory !== undefined;
  const selectedTabIndex = settingsTabs.findIndex(({ id }) => id === selectedTab);
  const showsApplicationSettings =
    showApplication || hostsApplicationSettings(applicationSettings, selectedTab);

  useLayoutEffect(() => {
    if (focusedTab.current && !focusedTab.current.isConnected) {
      sectionNav.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus();
    }
  });

  const selectTab = (tab: string) => {
    setSearchTarget(null);
    const category = applicationCategories.find((name) => categoryTabKey(name) === tab);
    if (category) applicationSettings.selectCategory(category);
    selectUrlTab(tab);
  };

  const load = useCallback(async () => {
    if (writing.current) return;
    const sent = (latest.current += 1);
    const current = () => mounted.current && sent === latest.current;
    try {
      const [{ pool: nextPool }, { settings: nextArchiveSettings }] = await Promise.all([
        runnerPool.read(account),
        archiveSettingsRead.read(account),
      ]);
      if (!current()) return;
      setPool(nextPool);
      setArchiveSettings(nextArchiveSettings);
      setRefusals((current) => withArchiveSettings(current, nextArchiveSettings));
      setLoadError(null);
    } catch (cause) {
      if (current()) fail(cause);
    } finally {
      if (current()) setLoading(false);
    }
  }, [account, fail, mounted]);

  const updates = useRuntimeUpgrades({
    enabled: selectedTab === 'versions',
    onAccessDenied: fail,
    onUpdated: () => void load(),
  });
  // Saving the package registry changes whom an update waits for, so read that at once. The first
  // revision is the page loading.
  const settingsRevision = applicationSettings.snapshot?.revision;
  const seenRevision = useRef(settingsRevision);
  const reloadUpdates = updates.reload;
  useEffect(() => {
    const seen = seenRevision.current;
    seenRevision.current = settingsRevision;
    if (seen !== undefined && seen !== settingsRevision && selectedTab === 'versions') {
      void reloadUpdates();
    }
  }, [settingsRevision, selectedTab, reloadUpdates]);
  const releases = useRuntimeVersions({
    runtimes: updates.items?.map((item) => item.runtime) ?? [],
    enabled: selectedTab === 'versions',
    onAccessDenied: fail,
    registry: String(applicationSettings.snapshot?.values.runtime_registry_url ?? ''),
  });

  useEffect(() => {
    void load();
    const timer = setInterval(() => {
      if (!document.hidden) void load();
    }, 30_000);
    return () => clearInterval(timer);
  }, [load]);
  useAgainAfterChange(() => void load());

  /** Once `subject` is saved again or its draft is discarded. */
  const forgetRefusal = (subject: string) =>
    setRefusals(({ [subject]: _answered, ...others }) => others);

  /**
   * Saves one reviewed change made on `tab`. The outcome goes back to the review that asked; the
   * tab also keeps saying a refusal.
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
    if (writing.current) return { saved: false };
    writing.current = true;
    setBusy(true);
    const subject = saveSubject(tab, item);
    forgetRefusal(subject);
    setNotice(null);
    // A poll started before a save must never restore the old value afterwards.
    latest.current += 1;
    try {
      const next = await action();
      if (!mounted.current) return { saved: false };
      apply(next);
      setNotice(message === null ? null : { tab, message });
      return { saved: true };
    } catch (cause) {
      if (accessDenied(cause)) {
        onDenied();
        return { saved: false };
      }
      const bucket = bucketRefused?.(cause) ?? null;
      const message = bucket?.message ?? getErrorMessage(cause);
      setRefusals((current) => ({ ...current, [subject]: { tab, message, bucket } }));
      return { saved: false, refusal: message };
    } finally {
      writing.current = false;
      setBusy(false);
    }
  };

  const saveVersion = (runtime: string, version: string | null, message: string) =>
    save(
      'versions',
      runtime,
      () => setAgentRuntimeVersion(runtime, version),
      (next) => {
        setPool(next);
        // A version chosen by hand withdraws an update.
        void updates.reload();
      },
      message,
    );

  const servers: NamedHost[] = serverInventory(
    pool?.hosts ?? [],
    pool?.execution_profile ?? 'untrusted-kata-v1',
  ).flatMap(({ name, host }) => (host && host.status !== 'disabled' ? [{ name, host }] : []));
  const definitions = pool?.host_setting_definitions ?? [];
  const showHostStatus = selectedTab === 'versions' || selectedTab === 'sandbox';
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
    if (!searchTarget || !content.current) return;
    const root = content.current;
    const focusTarget = () => {
      const target = document.getElementById(searchTarget);
      if (!target || !root.contains(target) || target.closest('[hidden]')) return false;
      openEnclosingDetails(target);
      let control = target.matches('input, select, textarea, button, [tabindex]')
        ? target
        : target.querySelector<HTMLElement>('input, select, textarea, button');
      if (control?.matches(':disabled')) {
        control = control.closest<HTMLElement>('[data-form-field], label, form') ?? target;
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
  }, [searchTarget, selectedTab]);

  return (
    // No scroll box of its own: the app's main column scrolls, and the section list and the review
    // bar stick to that.
    <div ref={content} lang="en" className="min-w-0 flex-1 overflow-x-clip">
      <section className={ADMIN_PAGE}>
        <PageHeader
          oneLine
          title="Settings"
          description="Configure the workspace, its integrations, and the servers its agents run on."
          details="Each setting change is reviewed before it is saved, and applies to the whole deployment. Accounts, SSH keys, Server setup, provided models, and the GitHub App are saved when you add or change them."
          actions={
            <SettingsSearch
              items={searchItems}
              loading={loading || applicationSettings.loading}
              onInteract={() => setSearchTarget(null)}
              onSelect={selectSearchResult}
            />
          }
        />
        <AdminNavigation current="settings" />
        <div className={`mt-6 ${SETTINGS_COLUMNS}`}>
          <div className="lg:sticky lg:top-5 lg:w-40 lg:shrink-0">
            <SettingsSectionNav
              tabs={settingsTabs}
              selected={selectedTab}
              onSelect={selectTab}
              nav={sectionNav}
              focusedTab={focusedTab}
            />
          </div>
          <div className={SETTINGS_CONTENT}>
            <SettingsSectionHeader
              tab={settingsTabs[selectedTabIndex]}
              action={
                showsApplicationSettings ? (
                  <RefreshSettingsButton settings={applicationSettings} />
                ) : undefined
              }
            />
            {showHostStatus && loadError && (
              <RetryNotice
                className={NOTICE}
                message={loadError}
                label="Retry"
                busy={busy}
                onRetry={() => void load()}
              />
            )}
            {Object.entries(refusals).map(
              ([subject, { tab, message, bucket }]) =>
                tab === selectedTab &&
                !bucket && (
                  <ErrorText key={subject} role="alert" className={NOTICE}>
                    {message}
                  </ErrorText>
                ),
            )}
            {notice?.tab === selectedTab && (
              <p role="status" className={NOTICE_MUTED}>
                {notice.message}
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
              <Outlined
                name="admin:settings"
                loading={isUnread(applicationSettings)}
                label="Loading application settings…"
                outline={<GroupOutline rows={4} row="h-20" />}
                mounted
              >
                <ApplicationSettingsFeedback settings={applicationSettings} />
                {applicationCategories.map((category) => {
                  const id = categoryTabKey(category);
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
                      {applicationSettings.snapshot && (
                        <ApplicationSettingsCategory
                          settings={applicationSettings}
                          category={category}
                          active={selectedTab === id}
                          showHeading={false}
                        />
                      )}
                    </div>
                  );
                })}
                {applicationSettings.snapshot && applicationCategories.length === 0 && (
                  <EmptyState className={NOTICE}>No application settings are available.</EmptyState>
                )}
              </Outlined>
            </div>
            <div
              role="tabpanel"
              id="admin-settings-panel-versions"
              aria-labelledby="admin-settings-tab-versions"
              hidden={selectedTab !== 'versions'}
              tabIndex={0}
            >
              <CardsLoading when={loading} />
              {pool && (
                <AgentVersions
                  menu={versionMenu}
                  servers={servers}
                  selected={pool.runtime_versions ?? {}}
                  busy={busy}
                  onChange={(runtime, version) =>
                    saveVersion(
                      runtime,
                      version || null,
                      version
                        ? `New ${agentName(runtime)} sandboxes use ${version}. Existing sessions keep their version.`
                        : `New ${agentName(runtime)} sandboxes use each server’s default version.`,
                    )
                  }
                  updates={updates.items}
                  registryWaitingOn={updates.waitingOn}
                  updateBusy={updates.busy}
                  updateError={updates.error}
                  onUpdate={updates.update}
                  releases={releases}
                  onRollback={(runtime, version) =>
                    saveVersion(
                      runtime,
                      version,
                      `New ${agentName(runtime)} sandboxes use ${version ?? 'each server’s default version'} again. Existing sessions keep their version.`,
                    )
                  }
                />
              )}
              <Below ready={!loading} className={SETTING_GROUP}>
                <HostedApplicationSettings
                  settings={applicationSettings}
                  tab="versions"
                  selected={selectedTab === 'versions'}
                />
              </Below>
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
              <CardsLoading when={isUnread(applicationSettings)} />
              <Below ready={!isUnread(applicationSettings)} className={SETTING_GROUP}>
                <CardsLoading when={loading} />
                {pool &&
                  (definitions.length > 0 ? (
                    <SandboxDefaults
                      definitions={definitions}
                      values={pool.host_settings}
                      servers={servers}
                      busy={busy}
                      // No notice: each setting's own line says how far a saved value has reached.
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
                    <EmptyState className={NOTICE}>No sandbox settings are available.</EmptyState>
                  ))}
                {archiveSettings && (
                  <SandboxArchiveSettingsCard
                    key={archiveEditorReset}
                    settings={archiveSettings}
                    hosts={servers.map(({ host }) => host)}
                    busy={busy}
                    refusal={refusals[ARCHIVE_SAVE]?.bucket ?? null}
                    focusEditOnMount={archiveEditorReset > 0}
                    onSave={(update) =>
                      save(
                        'sandbox',
                        'archive',
                        () => updateSandboxArchiveSettings(update),
                        (next) => {
                          setArchiveSettings(next);
                          // A successful idempotent retry may keep the same revision, so the editor
                          // is reset explicitly, not by a revision key.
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
              </Below>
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
