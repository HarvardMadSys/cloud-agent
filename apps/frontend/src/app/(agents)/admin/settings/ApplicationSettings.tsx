'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  getAgentAdminSettings,
  setAgentAdminSettings,
  type AdminSettingDefinition,
  type AdminSettingValue,
  type AgentAdminSettings,
} from '@/lib/api/adminSettings';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { AdvancedSettings, usePendingEditors } from '../SettingsSection';
import { accessDenied } from '../shared';
import { ApplicationSettingGroup } from './ApplicationSettingGroup';
import { SettingsIcon } from './SettingsIcon';
import {
  applicationCategory,
  categoryTabKey,
  compareCategories,
  organizeCategory,
} from './settingsOrganization';
import { GOVERNING_SETTINGS, inactiveSettingGovernor, settingReader } from './settingsVisibility';

const BUTTON_CLASS = 'ui-button ui-button-secondary min-h-11';
const ADVANCED_DESCRIPTION =
  'Timeouts, intervals, rate limits and other tuning that most deployments keep at their defaults.';

interface ApplicationSettingsOptions {
  onAccessDenied?: (cause: unknown) => void;
  recoveryToken?: string;
  onRevealCategory?: (category: string) => void;
  enabled?: boolean;
}

/** Why the server refused a save, for the group that made it to show. */
export interface SaveRefusal {
  message: string;
  /** The setting the server named as not valid, when it named one. */
  setting: string | null;
}

/** The setting a refused save named (`details.setting`), or `null` when it named none. */
function refusedSetting(cause: unknown): string | null {
  const setting = cause instanceof APIError ? cause.details?.setting : undefined;
  return typeof setting === 'string' ? setting : null;
}

export function useApplicationSettings({
  onAccessDenied,
  recoveryToken,
  onRevealCategory,
  enabled = true,
}: ApplicationSettingsOptions = {}) {
  const [snapshot, setSnapshot] = useState<AgentAdminSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [denied, setDenied] = useState(false);
  // Only a failed read is the page's to show, with Retry: reading again can
  // fix it. A refused save is its group's, beside the fields it is about.
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saved, setSaved] = useState<Record<string, number>>({});
  const [selectedCategory, setSelectedCategory] = useState<string | null>(null);
  const [focusField, setFocusField] = useState<string | null>(null);
  const [governingDrafts, setGoverningDrafts] = useState<Record<string, string>>({});
  const previousHash = useRef<string | null>(null);
  const mounted = useRef(false);
  const writing = useRef(false);
  const revoked = useRef(false);
  const request = useRef<AbortController | null>(null);
  const sequence = useRef(0);

  /** Whether `cause` says admin access is gone; then nothing is read or shown any more. */
  const revokedBy = useCallback(
    (cause: unknown) => {
      if (!accessDenied(cause)) return false;
      revoked.current = true;
      request.current?.abort();
      sequence.current += 1;
      setSnapshot(null);
      setLoadError(null);
      setNotice(null);
      setDenied(true);
      onAccessDenied?.(cause);
      return true;
    },
    [onAccessDenied],
  );

  const fail = useCallback(
    (cause: unknown) => {
      if (!revokedBy(cause)) setLoadError(getErrorMessage(cause));
    },
    [revokedBy],
  );

  const load = useCallback(async () => {
    if (!enabled || writing.current || revoked.current) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const current = ++sequence.current;
    try {
      const next = recoveryToken
        ? await getAgentAdminSettings(controller.signal, recoveryToken)
        : await getAgentAdminSettings(controller.signal);
      if (!mounted.current || controller.signal.aborted || current !== sequence.current) return;
      setSnapshot(next);
      setLoadError(null);
    } catch (cause) {
      if (!mounted.current || controller.signal.aborted || current !== sequence.current) return;
      fail(cause);
    } finally {
      if (mounted.current && current === sequence.current) setLoading(false);
    }
  }, [enabled, fail, recoveryToken]);

  useEffect(() => {
    if (!enabled) {
      revoked.current = true;
      request.current?.abort();
      sequence.current += 1;
      setSnapshot(null);
      setNotice(null);
      setLoadError(null);
      setFocusField(null);
      setDenied(true);
      return;
    }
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
  }, [enabled, load]);

  const read = useMemo(() => settingReader(snapshot, governingDrafts), [snapshot, governingDrafts]);
  const isSettingVisible = useCallback(
    (key: string) => inactiveSettingGovernor(key, read) === null,
    [read],
  );
  // A link to a field that does not apply opens the provider or switch that governs it.
  const linkedDefinition = useCallback(
    (key: string) => {
      const definitions = snapshot?.definitions ?? [];
      const governor = inactiveSettingGovernor(key, read);
      return (
        (governor && definitions.find((field) => field.key === governor)) ||
        definitions.find((field) => field.key === key)
      );
    },
    [snapshot, read],
  );

  useEffect(() => {
    const revealHash = () => {
      const hash = window.location.hash;
      if (hash === previousHash.current) return;
      const prefix = '#application-setting-';
      if (!hash.startsWith(prefix)) {
        previousHash.current = hash;
        return;
      }
      if (!snapshot) return;
      previousHash.current = hash;
      let key: string;
      try {
        key = decodeURIComponent(hash.slice(prefix.length));
      } catch {
        return;
      }
      const definition = linkedDefinition(key);
      if (!definition) return;
      const category = applicationCategory(definition);
      setSelectedCategory(category);
      onRevealCategory?.(category);
      setFocusField(definition.key);
    };
    revealHash();
    window.addEventListener('hashchange', revealHash);
    return () => window.removeEventListener('hashchange', revealHash);
  }, [snapshot, onRevealCategory, linkedDefinition]);

  /**
   * Apply `changes` as reviewed at `revision`. A refusal is handed back for the
   * group that made it to show; `saved` is false without one when nothing was
   * sent, admin access is gone, or the answer came too late to matter.
   */
  const save = async (
    changes: Record<string, AdminSettingValue | null>,
    notice: string,
    revision: number,
  ): Promise<{ saved: boolean; refusal?: SaveRefusal }> => {
    if (!enabled || writing.current || revoked.current) return { saved: false };
    writing.current = true;
    setBusy(true);
    setNotice(null);
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const current = ++sequence.current;
    try {
      const next = recoveryToken
        ? await setAgentAdminSettings(changes, revision, controller.signal, recoveryToken)
        : await setAgentAdminSettings(changes, revision, controller.signal);
      if (!mounted.current || controller.signal.aborted || current !== sequence.current)
        return { saved: false };
      setSnapshot(next);
      // The answer is the current settings: a read that failed before no longer matters.
      setLoadError(null);
      setGoverningDrafts((previous) => withoutKeys(previous, Object.keys(changes)));
      // Reset every saved row to its canonical value; unrelated edits stay intact.
      setSaved((previous) => {
        const updated = { ...previous };
        for (const changedKey of Object.keys(changes)) {
          updated[changedKey] = (previous[changedKey] ?? 0) + 1;
        }
        return updated;
      });
      setNotice(notice);
      return { saved: true };
    } catch (cause) {
      if (!mounted.current || controller.signal.aborted || current !== sequence.current)
        return { saved: false };
      if (revokedBy(cause)) return { saved: false };
      return {
        saved: false,
        refusal: { message: getErrorMessage(cause), setting: refusedSetting(cause) },
      };
    } finally {
      writing.current = false;
      if (mounted.current) setBusy(false);
    }
  };

  const byCategory = new Map<string, AdminSettingDefinition[]>();
  for (const definition of snapshot?.definitions ?? []) {
    const category = applicationCategory(definition);
    byCategory.set(category, [...(byCategory.get(category) ?? []), definition]);
  }
  const groups = new Map(
    [...byCategory].sort(([first], [second]) => compareCategories(first, second)),
  );
  const currentCategory =
    selectedCategory && groups.has(selectedCategory)
      ? selectedCategory
      : groups.keys().next().value;

  const revealSetting = (key: string) => {
    const definition = linkedDefinition(key);
    if (!definition) return;
    const category = applicationCategory(definition);
    setSelectedCategory(category);
    onRevealCategory?.(category);
    setFocusField(definition.key);
  };

  const clearFocusField = useCallback(() => setFocusField(null), []);

  /** Share (or with `undefined`, withdraw) an editor's unsaved governing value. */
  const setGoverningDraft = useCallback((key: string, value: string | undefined) => {
    if (!GOVERNING_SETTINGS.has(key)) return;
    setGoverningDrafts((previous) =>
      value === undefined ? withoutKeys(previous, [key]) : { ...previous, [key]: value },
    );
  }, []);

  const clearGoverningDrafts = useCallback((keys: string[]) => {
    setGoverningDrafts((previous) => withoutKeys(previous, keys));
  }, []);

  return {
    snapshot,
    loading,
    busy,
    denied,
    loadError,
    notice,
    saved,
    groups,
    currentCategory,
    selectCategory: setSelectedCategory,
    focusField,
    clearFocusField,
    load,
    save,
    revealSetting,
    recoveryToken,
    isSettingVisible,
    setGoverningDraft,
    clearGoverningDrafts,
  };
}

function withoutKeys(values: Record<string, string>, keys: string[]): Record<string, string> {
  if (!keys.some((key) => key in values)) return values;
  return Object.fromEntries(Object.entries(values).filter(([key]) => !keys.includes(key)));
}

export type ApplicationSettingsState = ReturnType<typeof useApplicationSettings>;

/** The key of a category's own tab, in the address bar and the tab's element ids. */
export function categoryTabId(category: string): string {
  return categoryTabKey(category);
}

/** Reads the application settings again, as they are saved now. */
export function RefreshSettingsButton({ settings }: { settings: ApplicationSettingsState }) {
  const { busy, loading, load } = settings;
  return (
    <button
      type="button"
      disabled={busy || loading}
      onClick={() => void load()}
      className="ui-button ui-button-ghost min-h-9 shrink-0 self-start text-xs sm:self-auto [@media(pointer:coarse)]:min-h-11"
    >
      Refresh settings
    </button>
  );
}

function ApplicationSettingsHeader({
  settings,
  title = 'Application settings',
}: {
  settings: ApplicationSettingsState;
  title?: string;
}) {
  return (
    <>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-lg font-semibold tracking-tight text-foreground">{title}</h2>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-surface-muted/60 px-2.5 py-1 text-[12px] font-medium text-muted">
            <SettingsIcon kind="lock" className="h-3 w-3" />
            Changes require review
          </span>
        </div>
        <RefreshSettingsButton settings={settings} />
      </div>
      <p className="mt-2 text-sm leading-6 text-secondary">
        View current values or edit a group. Saved changes apply across the deployment.
      </p>
    </>
  );
}

export function ApplicationSettingsFeedback({ settings }: { settings: ApplicationSettingsState }) {
  const { loading, loadError, busy, load, notice, snapshot, recoveryToken, revealSetting } =
    settings;
  return (
    <>
      {loading && (
        <p role="status" className="mt-5 rounded-xl bg-surface-muted p-4 text-sm text-muted">
          Loading application settings…
        </p>
      )}
      {loadError && (
        <div
          role="alert"
          className="mt-5 flex flex-col items-start gap-3 rounded-xl border border-status-error/20 bg-status-error/5 p-4 text-sm text-status-error sm:flex-row sm:items-center sm:justify-between"
        >
          <span className="min-w-0 break-words">{loadError}</span>
          <button
            type="button"
            disabled={busy}
            onClick={() => void load()}
            className={`${BUTTON_CLASS} shrink-0`}
          >
            Retry application settings
          </button>
        </div>
      )}
      {notice && (
        <p
          role="status"
          className="mt-5 break-words rounded-xl border border-status-success/20 bg-status-success/5 p-4 text-sm text-status-success"
        >
          {notice}
        </p>
      )}
      {snapshot?.setup?.required && (
        <div
          role="status"
          className="mt-5 rounded-xl border border-status-warning/20 bg-status-warning/5 p-4 text-sm leading-6 text-status-warning"
        >
          <h3 className="font-semibold">Administrator setup required</h3>
          <p className="mt-1">Complete the missing settings below to enable these features.</p>
          {snapshot.setup.groups
            .filter((group) => group.needs_setup)
            .map((group) => (
              <div key={group.key} className="mt-3">
                <p className="font-medium">{group.label}</p>
                <ul className="mt-1 list-inside list-disc">
                  {group.missing.map((field) => (
                    <li key={field.key}>
                      <a
                        className="ui-focus-ring rounded underline underline-offset-4"
                        href={`#application-setting-${field.key}`}
                        onClick={() => revealSetting(field.key)}
                      >
                        {field.label}
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          {snapshot.setup.bootstrap_missing.map((field) => (
            <p key={field.key} className="mt-3">
              Ask the deployment administrator to configure {field.label} before saving credentials.
            </p>
          ))}
        </div>
      )}
      {recoveryToken && snapshot?.setup && !snapshot.setup.required && (
        <p
          role="status"
          className="mt-5 rounded-xl border border-status-success/20 bg-status-success/5 p-4 text-sm text-status-success"
        >
          Required setup is complete. You can return to sign-in.
        </p>
      )}
    </>
  );
}

export function ApplicationSettingsCategory({
  settings,
  category,
  active,
  showHeading = true,
}: {
  settings: ApplicationSettingsState;
  category: string;
  active: boolean;
  showHeading?: boolean;
}) {
  const { groups, focusField, clearFocusField, isSettingVisible } = settings;
  const definitions = groups.get(category);
  const id = `application-settings-category-${encodeURIComponent(category)}`;
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [advancedPending, reportPending] = usePendingEditors();

  // Every related group appears exactly once: the ones administrators change
  // most first, then tuning under a collapsed Advanced section. A group whose
  // fields do not apply, or whose section is collapsed, stays mounted, so its
  // unsaved edits survive.
  const organized = organizeCategory(definitions ?? []);
  const advancedFields = organized.advanced.flatMap(({ fields }) => fields);
  const shownAdvanced = advancedFields.filter((field) => isSettingVisible(field.key)).length;
  const focusAdvanced = advancedFields.some((field) => field.key === focusField);

  useEffect(() => {
    if (!active || !focusField || !definitions?.some((field) => field.key === focusField)) return;
    // A link or search result inside Advanced opens it, and focuses once that has rendered.
    if (focusAdvanced && !advancedOpen) {
      setAdvancedOpen(true);
      return;
    }
    const input = document.getElementById(`application-setting-${focusField}`);
    input?.focus();
    input?.scrollIntoView?.({ block: 'center' });
    clearFocusField();
  }, [active, focusField, definitions, clearFocusField, focusAdvanced, advancedOpen]);

  return (
    <section
      id={id}
      aria-labelledby={showHeading ? `${id}-heading` : undefined}
      className={showHeading ? 'overflow-hidden rounded-xl border border-border' : undefined}
      hidden={!active}
    >
      {showHeading && (
        <h3
          id={`${id}-heading`}
          className="border-b border-border bg-surface-muted px-4 py-3 text-sm font-semibold text-foreground sm:px-5"
        >
          {category}
        </h3>
      )}
      <div className={showHeading ? 'px-4 sm:px-5' : undefined}>
        <div className="mt-5">
          {!definitions?.some((field) => isSettingVisible(field.key)) && (
            <p className="py-4 text-sm text-secondary">No settings on this page.</p>
          )}
          {organized.groups.map(({ title, fields }) => (
            <ApplicationSettingGroup
              key={title}
              title={title}
              fields={fields}
              settings={settings}
            />
          ))}
          {organized.advanced.length > 0 && (
            <div hidden={shownAdvanced === 0}>
              <AdvancedSettings
                count={shownAdvanced}
                description={ADVANCED_DESCRIPTION}
                open={advancedOpen}
                onOpenChange={setAdvancedOpen}
                pending={advancedPending}
              >
                {organized.advanced.map(({ title, fields }) => (
                  <ApplicationSettingGroup
                    key={title}
                    title={title}
                    fields={fields}
                    settings={settings}
                    onPendingChange={reportPending}
                  />
                ))}
              </AdvancedSettings>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

export default function ApplicationSettings(options: ApplicationSettingsOptions) {
  const settings = useApplicationSettings(options);
  const { denied, snapshot, groups, currentCategory } = settings;
  if (denied) {
    return (
      <p
        role="alert"
        className="mt-6 rounded-xl border border-status-error/20 bg-status-error/5 p-4 text-sm text-status-error"
      >
        Admin access required.
      </p>
    );
  }

  return (
    <section className="ui-card mt-6 p-4 sm:p-6" aria-label="Application settings">
      <ApplicationSettingsHeader settings={settings} />
      <ApplicationSettingsFeedback settings={settings} />
      {groups.size > 0 && (
        <div className="mt-6 grid gap-6 lg:grid-cols-[180px_minmax(0,1fr)]">
          <nav
            aria-label="Application setting categories"
            className="flex gap-1 overflow-x-auto rounded-lg bg-surface-muted p-1 lg:flex-col lg:self-start"
          >
            {[...groups].map(([category, definitions]) => (
              <button
                key={category}
                type="button"
                aria-pressed={currentCategory === category}
                aria-controls={`application-settings-category-${encodeURIComponent(category)}`}
                onClick={() => settings.selectCategory(category)}
                className={`ui-focus-ring flex min-h-11 shrink-0 items-center justify-between gap-3 rounded-md px-3 py-2 text-left text-sm font-medium transition-colors ${
                  currentCategory === category
                    ? 'bg-surface text-foreground shadow-sm'
                    : 'text-secondary hover:text-foreground'
                }`}
              >
                <span>{category}</span>
                <span
                  aria-hidden="true"
                  className="rounded bg-surface-muted px-1.5 py-0.5 text-xs text-muted"
                >
                  {definitions.filter((field) => settings.isSettingVisible(field.key)).length}
                </span>
              </button>
            ))}
          </nav>
          <div className="min-w-0">
            {/* Keep fields mounted so switching categories preserves unsaved edits. */}
            {[...groups.keys()].map((category) => (
              <ApplicationSettingsCategory
                key={category}
                settings={settings}
                category={category}
                active={currentCategory === category}
              />
            ))}
          </div>
        </div>
      )}
      {snapshot && groups.size === 0 && (
        <p className="mt-5 rounded-xl bg-surface-muted p-4 text-sm text-secondary">
          No application settings are available.
        </p>
      )}
    </section>
  );
}
