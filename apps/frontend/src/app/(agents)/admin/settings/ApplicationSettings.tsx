'use client';

import { CancelledError, QueryClient, useQuery } from '@tanstack/react-query';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import type { Change, Saved, SettingField } from '@/components/features/admin/values/types';
import {
  useValueEditor,
  type ValueReader,
} from '@/components/features/admin/values/useValueEditor';
import { SettingRowsOutline } from '@/components/features/admin/values/SettingRowsOutline';
import { ValueEditing } from '@/components/features/admin/values/ValueEditing';
import { idOf } from '@/components/features/admin/values/words';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { SectionList } from '@/components/ui/SectionList';
import { setAgentAdminSettings, type AgentAdminSettings } from '@/lib/api/adminSettings';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { getErrorMessage } from '@/lib/utils/errors';
import { useMountedRef } from '@/lib/useMountedRef';
import { usePoll } from '@/lib/usePoll';
import { ErrorText } from '@/components/ui/ErrorText';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { SECTION_HEADING } from '@/components/ui/Section';
import { Bone } from '@/components/ui/Bone';
import { Callout } from '@/components/ui/Callout';

import { AtFoot } from '../AdminNoticePlace';
import { adminSettingsQuery, readAdminSettings, saveAdminSettings } from '../adminReads';
import { accessDenied, dateTime } from '../shared';
import { ApplicationSettingGroup, controlId, FoldedSettingGroup } from './ApplicationSettingGroup';
import { APPLICATION, applicationCategories, savedIn } from './applicationFields';
import { applicationSave } from './applicationSave';
import { IssuerConsequence } from './IssuerChangeImpact';
import { NOTICE, SETTING_GROUP, SETTING_GROUP_HEAD } from './settingRows';
import { applicationCategoryTab } from './settingsOrganization';
import { secretsToEnterAgain } from './settingSecrets';
import { inactiveSettingGovernor } from './settingsVisibility';

interface ApplicationSettingsOptions {
  onAccessDenied?: (cause: unknown) => void;
  recoveryToken?: string;
  onRevealCategory?: (category: string) => void;
}

const COUNTS = { provider_links: IssuerConsequence };

/** Whether a setting applies while others have the values `valueOf` reads. */
const governorOf = (key: string, valueOf: ValueReader) =>
  inactiveSettingGovernor(key, (governing) =>
    String(valueOf({ document: APPLICATION, key: governing }) ?? ''),
  );
const applies = ({ key }: SettingField, valueOf: ValueReader) => governorOf(key, valueOf) === null;

/**
 * Saves the settings and reads them, from wherever the administrator is by then: Undo stays in
 * reach for a while after they left the page.
 */
function useSettingsStore(
  client: QueryClient,
  recoveryToken: string | undefined,
  revokedBy: (cause: unknown) => boolean,
) {
  const account = useSignedInAccount();
  const [busy, setBusy] = useState(false);
  const writing = useRef(false);
  const mounted = useMountedRef();
  /** The page's own read, which a save makes out of date. */
  const request = useRef<AbortController | null>(null);

  const save = useMemo(() => {
    const { queryKey } = adminSettingsQuery(account, recoveryToken);
    // Never aborted: a save goes on when the page is left.
    const { signal } = new AbortController();
    const readAgain = () => readAdminSettings(client, account, signal, recoveryToken);
    const send = applicationSave({
      current: async () => client.getQueryData<AgentAdminSettings>(queryKey) ?? readAgain(),
      readAgain,
      send: async (values, revision) => {
        try {
          const answer = setAgentAdminSettings(values, revision, signal, recoveryToken);
          await saveAdminSettings(client, account, signal, () => answer);
          return await answer;
        } catch (cause) {
          revokedBy(cause);
          throw cause;
        }
      },
    });
    return async (changes: Change[], note: string) => {
      if (writing.current) return { failed: 'Another change is being saved. Try again.' };
      // Undo is still on screen after setup is locked, and the token goes with setup.
      if (recoveryToken && !mounted.current) return { failed: 'Setup is locked.' };
      writing.current = true;
      setBusy(true);
      request.current?.abort();
      request.current = null;
      try {
        return await send(changes, note);
      } finally {
        writing.current = false;
        setBusy(false);
      }
    };
  }, [client, account, recoveryToken, revokedBy, mounted]);
  return { save, busy, writing, request };
}

export function useApplicationSettings({
  onAccessDenied,
  recoveryToken,
  onRevealCategory,
}: ApplicationSettingsOptions = {}) {
  const account = useSignedInAccount();
  // What a recovery token reads stays in a cache of its own, which goes with the page.
  const [client] = useState(() => (recoveryToken ? new QueryClient() : appQueryClient));
  const settingsQuery = useMemo(
    () => adminSettingsQuery(account, recoveryToken),
    [account, recoveryToken],
  );
  // `load` does every read: the shared answer shows at once, and opening the editor reads again.
  const { data: snapshot = null, dataUpdatedAt: readAt } = useQuery(
    { ...settingsQuery, enabled: false },
    client,
  );
  const [loading, setLoading] = useState(true);
  const [denied, setDenied] = useState(false);
  // Only a failed read is the page's to show, with Retry. A refused save is said in the review.
  const [failedRead, setFailedRead] = useState<{ why: string; at: number } | null>(null);
  const [selectedCategory, setSelectedCategory] = useState<string | null>(null);
  const [focusField, setFocusField] = useState<string | null>(null);
  const previousHash = useRef<string | null>(null);

  /** Whether `cause` says admin access is gone; then nothing is read or shown any more. */
  const revokedBy = useCallback(
    (cause: unknown) => {
      if (!accessDenied(cause)) return false;
      setDenied(true);
      onAccessDenied?.(cause);
      return true;
    },
    [onAccessDenied],
  );
  const { save, busy, writing, request } = useSettingsStore(client, recoveryToken, revokedBy);

  const load = useCallback(async () => {
    if (writing.current) return;
    // An unanswered read of this editor's starts over; one that another view began is joined.
    if (request.current) {
      request.current.abort();
      void client.cancelQueries({ queryKey: settingsQuery.queryKey });
    }
    const controller = new AbortController();
    request.current = controller;
    try {
      await readAdminSettings(client, account, controller.signal, recoveryToken);
      if (controller.signal.aborted) return;
      setFailedRead(null);
    } catch (cause) {
      // The session ended, and the page goes with it.
      if (controller.signal.aborted || cause instanceof CancelledError) return;
      if (!revokedBy(cause)) setFailedRead({ why: getErrorMessage(cause), at: Date.now() });
    } finally {
      if (!controller.signal.aborted) {
        request.current = null;
        setLoading(false);
      }
    }
  }, [revokedBy, client, account, recoveryToken, settingsQuery, writing, request]);

  useEffect(() => {
    if (denied) return;
    void load();
    return () => request.current?.abort();
  }, [denied, load, request]);
  usePoll(load, denied ? null : 30_000);

  const categories = useMemo(() => applicationCategories(snapshot), [snapshot]);
  const groups = useMemo(
    () => new Map(categories.map((category) => [category.name, category])),
    [categories],
  );
  const fields = useMemo(
    () =>
      categories.flatMap(({ groups, advanced }) =>
        [...groups, ...advanced].flatMap((group) => group.fields),
      ),
    [categories],
  );
  const savedOf = useCallback((field: SettingField): Saved => savedIn(snapshot, field), [snapshot]);
  /** Asks for a secret again where its server changes, as the save would. */
  const check = (changes: Change[]) => {
    const changed = new Set(changes.map(({ key }) => key));
    const again = snapshot ? secretsToEnterAgain(changed, snapshot) : {};
    return Object.fromEntries(
      Object.entries(again).map(([key, said]) => [idOf({ document: APPLICATION, key }), said]),
    );
  };
  const show = ({ key }: SettingField) => {
    const category = categories.find(({ groups, advanced }) =>
      [...groups, ...advanced].some((group) => group.fields.some((field) => field.key === key)),
    );
    if (!category) return;
    setSelectedCategory(category.name);
    onRevealCategory?.(category.name);
    setFocusField(key);
  };
  const editor = useValueEditor({ fields, savedOf, save, applies, check, onShow: show });

  const revealSetting = (key: string) => {
    // A link to a field that does not apply opens the provider or switch that governs it.
    const governor = governorOf(key, editor.valueOf);
    const find = (wanted: string | null) => fields.find((field) => field.key === wanted);
    const field = find(governor) ?? find(key);
    if (field) show(field);
  };
  const reveal = useRef(revealSetting);
  reveal.current = revealSetting;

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
      reveal.current(key);
    };
    revealHash();
    window.addEventListener('hashchange', revealHash);
    return () => window.removeEventListener('hashchange', revealHash);
  }, [snapshot]);

  const currentCategory =
    selectedCategory && groups.has(selectedCategory)
      ? selectedCategory
      : groups.keys().next().value;

  const clearFocusField = useCallback(() => setFocusField(null), []);

  return {
    snapshot,
    /** When the settings on screen were read. */
    readAt,
    /** Nothing is read yet. */
    loading: loading && !snapshot,
    busy,
    denied,
    // A save, or another view's read, may have answered since.
    loadError: failedRead && failedRead.at >= readAt ? failedRead.why : null,
    groups,
    currentCategory,
    selectCategory: setSelectedCategory,
    focusField,
    clearFocusField,
    load,
    revealSetting,
    recoveryToken,
    editor,
  };
}

/** How many settings of `category` apply now, and how many of those are not saved. */
export function countIn({ groups, editor }: ApplicationSettingsState, category: string) {
  const { groups: open = [], advanced = [] } = groups.get(category) ?? {};
  const ids = new Set([...open, ...advanced].flatMap(({ fields }) => fields.map(idOf)));
  return {
    shown: editor.fields.filter((field) => ids.has(idOf(field))).length,
    unsaved: editor.unsaved.filter(({ id }) => ids.has(id)).length,
  };
}

export type ApplicationSettingsState = ReturnType<typeof useApplicationSettings>;

export function RefreshSettingsButton({ settings }: { settings: ApplicationSettingsState }) {
  const { busy, loading, load } = settings;
  return (
    <button
      type="button"
      disabled={busy || loading}
      onClick={() => void load()}
      className="ui-button ui-button-ghost shrink-0 self-start text-xs sm:self-auto"
    >
      Refresh settings
    </button>
  );
}

function ApplicationSettingsHeader({ settings }: { settings: ApplicationSettingsState }) {
  return (
    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <h2 className="text-lg font-semibold tracking-tight text-foreground">Application settings</h2>
      <RefreshSettingsButton settings={settings} />
    </div>
  );
}

/** What stands in for the settings while they are read for the first time. */
export function ApplicationSettingsOutline() {
  return (
    <div>
      <div className={SETTING_GROUP_HEAD}>
        <Bone className="my-[7px] h-2.5 w-32" />
      </div>
      <SettingRowsOutline rows={4} />
    </div>
  );
}

export function ApplicationSettingsFeedback({ settings }: { settings: ApplicationSettingsState }) {
  const { loadError, busy, load, snapshot, recoveryToken, revealSetting } = settings;
  return (
    <>
      {/* Once the console shows settings, a read that fails is said at its foot. */}
      {loadError && (!snapshot || recoveryToken) && (
        <RetryNotice
          className={NOTICE}
          message={loadError}
          label="Retry application settings"
          busy={busy}
          onRetry={() => void load()}
        />
      )}
      {snapshot?.setup?.required && (
        <Callout role="status" className={NOTICE}>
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
        </Callout>
      )}
      {recoveryToken && snapshot?.setup && !snapshot.setup.required && (
        <p role="status" className={`${NOTICE} text-status-success`}>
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
  const { groups, focusField, clearFocusField, recoveryToken } = settings;
  const content = groups.get(category);
  const id = `application-settings-category-${encodeURIComponent(category)}`;
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(new Set());
  const unfold = useCallback((title: string, open: boolean) => {
    setUnfolded((titles) => {
      const next = new Set(titles);
      if (open) next.add(title);
      else next.delete(title);
      return next;
    });
  }, []);

  useEffect(() => {
    if (!active || !focusField || !content) return;
    const holding = (group: { fields: SettingField[] }) =>
      group.fields.some((field) => field.key === focusField);
    const folded = content.advanced.find(holding);
    if (!folded && !content.groups.some(holding)) return;
    // A link or search result inside a folded group opens it, and focuses once that has rendered.
    if (folded && !unfolded.has(folded.title)) {
      unfold(folded.title, true);
      return;
    }
    const control = document.getElementById(controlId(focusField));
    control?.focus();
    control?.scrollIntoView?.({ block: 'center' });
    clearFocusField();
  }, [active, focusField, content, clearFocusField, unfolded, unfold]);

  const { shown } = countIn(settings, category);
  const address = recoveryToken
    ? undefined
    : `${window.location.origin}/admin/settings?tab=${applicationCategoryTab(category)}`;
  const advanced = content?.advanced ?? [];
  const applying = new Set(settings.editor.fields.map(idOf));
  const anyAdvanced = advanced.some(({ fields }) => fields.some((one) => applying.has(idOf(one))));
  return (
    <section id={id} aria-labelledby={showHeading ? `${id}-heading` : undefined} hidden={!active}>
      {showHeading && (
        <h3 id={`${id}-heading`} className="mb-5 text-lg font-semibold tracking-tight">
          {category}
        </h3>
      )}
      {!shown && <EmptyState className="py-4 text-sm">No settings on this page.</EmptyState>}
      {content?.groups.map(({ title, fields }) => (
        <ApplicationSettingGroup
          key={title}
          title={title}
          fields={fields}
          settings={settings}
          address={address}
        />
      ))}
      {anyAdvanced && (
        <div role="group" aria-labelledby={`${id}-advanced`} className={SETTING_GROUP}>
          <div className={SETTING_GROUP_HEAD}>
            <h4 id={`${id}-advanced`} className={SECTION_HEADING}>
              Advanced
            </h4>
          </div>
          {advanced.map(({ title, fields }) => (
            <FoldedSettingGroup
              key={title}
              title={title}
              fields={fields}
              settings={settings}
              address={address}
              open={unfolded.has(title)}
              onOpenChange={(open) => unfold(title, open)}
            />
          ))}
        </div>
      )}
    </section>
  );
}

/** The bar, the review and the question before leaving, once for all application settings. */
export function ApplicationSettingsEditing({ settings }: { settings: ApplicationSettingsState }) {
  const { loadError, snapshot, readAt, recoveryToken, busy, load, editor } = settings;
  return (
    <>
      {loadError && snapshot && !recoveryToken && (
        <AtFoot>
          <RetryNotice
            tone="warning"
            className="pointer-events-auto mt-2 rounded-[10px] border border-border bg-surface-raised px-4 py-2 text-sm shadow-card"
            message={`Could not refresh. Showing ${dateTime(new Date(readAt).toISOString(), { form: 'time' })}.`}
            detail={loadError}
            label="Try again"
            busy={busy}
            onRetry={() => void load()}
          />
        </AtFoot>
      )}
      <ValueEditing editor={editor} counts={COUNTS} />
    </>
  );
}

export default function ApplicationSettings(options: ApplicationSettingsOptions) {
  const settings = useApplicationSettings(options);
  const { denied, snapshot, groups, currentCategory } = settings;
  if (denied) {
    return (
      <ErrorText role="alert" className="mt-6 text-sm">
        Admin access required.
      </ErrorText>
    );
  }

  return (
    <section className="ui-card mt-6 p-4 sm:p-6" aria-label="Application settings">
      <ApplicationSettingsHeader settings={settings} />
      {settings.loading && (
        <LoadingLine className={NOTICE}>Loading application settings…</LoadingLine>
      )}
      <ApplicationSettingsFeedback settings={settings} />
      {groups.size > 0 && (
        <div className="mt-6 grid gap-6 lg:grid-cols-[180px_minmax(0,1fr)]">
          <nav aria-label="Application setting categories" className="lg:self-start">
            <SectionList
              kind="pressed"
              items={[...groups.keys()].map((category) => {
                const { shown, unsaved } = countIn(settings, category);
                return {
                  value: category,
                  label: category,
                  count: unsaved ? undefined : shown,
                  unsaved,
                  controls: `application-settings-category-${encodeURIComponent(category)}`,
                };
              })}
              current={currentCategory}
              onChange={settings.selectCategory}
            />
          </nav>
          <div className="min-w-0">
            {[...groups.keys()].map((category) => (
              <ApplicationSettingsCategory
                key={category}
                settings={settings}
                category={category}
                active={currentCategory === category}
              />
            ))}
            <ApplicationSettingsEditing settings={settings} />
          </div>
        </div>
      )}
      {snapshot && groups.size === 0 && (
        <EmptyState className="mt-5 text-sm">No application settings are available.</EmptyState>
      )}
    </section>
  );
}
