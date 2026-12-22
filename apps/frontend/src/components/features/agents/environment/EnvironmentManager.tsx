'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import {
  SettingsBadge,
  SettingsGroup,
  SettingsLoading,
  SettingsRow,
  SettingsSection,
  StatusText,
  type StatusTone,
} from '@/components/features/settings/layout';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import { Select } from '@/components/ui/Select';
import { RowMenu } from '@/components/ui/RowMenu';
import { getAgentConfig } from '@/lib/api/agents';
import {
  copyEnvironment,
  deleteEnvironment,
  deleteEnvironmentSnapshot,
  listEnvironments,
  rebuildEnvironmentSnapshot,
  setEnvironmentDefault,
} from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentTeam, SavedEnvironment } from '@/lib/api/environments';
import { listTeams } from '@/lib/api/teams';
import { failure, say, type Message, type Translator } from '@/lib/i18n/translate';
import { EnvironmentDialog } from './EnvironmentDialog';
import { OwnerSelect } from './OwnerSelect';
import { ACTIVE_STATES, snapshotStatus, testStatus, variableCount } from './EnvironmentStatus';

// A finger gets the full target.
const ROW_HEIGHT = 'min-h-8 [@media(pointer:coarse)]:min-h-11';
const ROW_BUTTON = `ui-button ui-button-secondary ${ROW_HEIGHT}`;
const ROW_GHOST = `ui-button ui-button-ghost ${ROW_HEIGHT}`;
const DETAILS = 'border-t border-border/60 pt-3';

/** A test's tone as the settings pages show it: one still running is not yet a result. */
const STATUS_TONE: Record<ReturnType<typeof testStatus>['tone'], StatusTone> = {
  success: 'success',
  error: 'error',
  warning: 'warning',
  progress: 'neutral',
  neutral: 'neutral',
};

export function emptyEnvironment(repo: string | null): EnvironmentConfig {
  return {
    id: null,
    repo,
    name: repo === null ? 'Global' : '',
    revision: 0,
    variables: [],
    setup_script: '',
    start_script: '',
    verify_script: '',
    actions: [],
  };
}

type RowAction = 'copy' | 'default' | 'rebuild' | 'discard' | 'remove';

/** A control in the row of environment `id`: its first one, or the one `selector` names. */
function rowControl(id: string | undefined, selector = 'button') {
  return id
    ? document.querySelector<HTMLElement>(`[data-environment-row="${id}"] ${selector}`)
    : null;
}

/**
 * It opens the row's copy form and confirmations, so focus goes back to it when one of them
 * closes.
 */
const rowMenu = (id: string | undefined) => rowControl(id, '[aria-haspopup="menu"]');

function rowActions(t: Translator, item: SavedEnvironment, snapshotsEnabled: boolean) {
  const editable = item.can_edit !== false;
  const menu: { action: RowAction; label: string }[] = [
    { action: 'copy', label: t('environment.copy') },
  ];
  if (!item.is_default) menu.push({ action: 'default', label: t('environment.makeDefault') });
  // Only a team's owner and admins change its snapshots and the environment itself.
  if (editable && snapshotsEnabled && item.setup_script)
    menu.push({ action: 'rebuild', label: t('environment.snapshot.rebuild') });
  if (editable && snapshotsEnabled && item.snapshot?.state === 'ready')
    menu.push({ action: 'discard', label: t('environment.snapshot.delete') });
  if (editable) menu.push({ action: 'remove', label: t('environment.remove') });
  return menu;
}

/** Two tags can follow a name, and a row's own `badge` holds one. */
function RowTitle({ environment }: { environment: SavedEnvironment }) {
  const t = useT();
  const team = environment.team
    ? t('environment.teamBadge', { team: environment.team.name })
    : null;
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className="min-w-0 break-words">{environment.name}</span>
      {environment.is_default || team ? (
        <span className="flex flex-wrap items-center gap-1.5 font-sans">
          {environment.is_default ? (
            <SettingsBadge>{t('environment.default')}</SettingsBadge>
          ) : null}
          {team ? <SettingsBadge>{team}</SettingsBadge> : null}
        </span>
      ) : null}
    </span>
  );
}

function RowDescription({
  environment,
  snapshots,
}: {
  environment: SavedEnvironment;
  snapshots: boolean;
}) {
  const t = useT();
  // An environment with nothing to install has nothing to prebuild.
  const snapshot =
    snapshots && environment.setup_script ? snapshotStatus(environment.snapshot) : null;
  return (
    <>
      {variableCount(t, environment.variables.length)} ·{' '}
      {t('environment.versionLabel', { revision: environment.revision })}
      {snapshot ? (
        <>
          {' · '}
          <span
            title={snapshot.title}
            className={snapshot.tone === 'error' ? 'text-status-error' : ''}
          >
            {t(snapshot.key)}
          </span>
        </>
      ) : null}
    </>
  );
}

/** Those you own or administer. */
async function editableTeams(): Promise<EnvironmentTeam[]> {
  const teams = await listTeams();
  return teams
    .filter((team) => team.role === 'owner' || team.role === 'admin')
    .map(({ id, name }) => ({ id, name }));
}

/**
 * The Environments page of My Settings. A team's environment is changed only by its owner and
 * admins; other members can view, test, copy and choose it.
 */
export function EnvironmentManager() {
  const t = useT();
  const [items, setItems] = useState<SavedEnvironment[] | null>(null);
  const [globals, setGlobals] = useState(emptyEnvironment(null));
  const [repos, setRepos] = useState<string[]>([]);
  const [editing, setEditing] = useState<EnvironmentConfig | null>(null);
  // Said as it is shown: the effect that sets it needs no `t`.
  const [error, setError] = useState<Message | null>(null);
  const [busy, setBusy] = useState(false);
  const [copying, setCopying] = useState<SavedEnvironment | null>(null);
  const [copyName, setCopyName] = useState('');
  const [copyRepo, setCopyRepo] = useState('');
  const [copyTeam, setCopyTeam] = useState('');
  const [teams, setTeams] = useState<EnvironmentTeam[]>([]);
  const copyRequest = useRef<{ fingerprint: string; key: string } | null>(null);
  // Once the editor that opens on a new copy closes, focus goes to the copy's row, or else to the
  // menu of the row it was copied from.
  const copied = useRef<{ from: string; to: string } | null>(null);
  useEffect(() => {
    if (editing || !copied.current) return;
    const { from, to } = copied.current;
    copied.current = null;
    (rowControl(to) ?? rowMenu(from))?.focus();
  }, [editing]);
  const heading = useRef<HTMLHeadingElement>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [discarding, setDiscarding] = useState<string | null>(null);
  const [snapshotsEnabled, setSnapshotsEnabled] = useState(false);
  // Only the most recently sent read may land: a poll sent before an action must not put back the
  // list that action changed.
  const latest = useRef(0);
  const load = useCallback(async () => {
    const request = ++latest.current;
    try {
      const result = await listEnvironments();
      if (request !== latest.current) return;
      setItems(result.environments);
      setGlobals(result.globals);
      setSnapshotsEnabled(Boolean(result.snapshots_enabled));
    } catch (e) {
      // A newer read is on its way and reports for itself.
      if (request === latest.current) throw e;
    }
  }, []);
  // A snapshot builds, and a test runs, on some host for a few minutes; follow
  // them until they settle.
  const building = (items ?? []).some(
    (item) =>
      item.snapshot?.state === 'queued' ||
      item.snapshot?.state === 'building' ||
      ACTIVE_STATES.includes(item.latest_test?.state ?? ''),
  );
  useEffect(() => {
    if (!building) return;
    const timer = setInterval(() => document.hidden || void load().catch(() => {}), 10_000);
    return () => clearInterval(timer);
  }, [building, load]);
  useEffect(() => {
    let active = true;
    void load().catch((e) => {
      if (active) setError(failure(e, 'common.failed'));
    });
    void getAgentConfig()
      .then((config) => {
        if (active) setRepos(config.repos);
      })
      .catch(() => {});
    // Without teams, everything here is simply your own.
    void editableTeams()
      .then((result) => {
        if (active) setTeams(result);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [load]);
  // While one request is out, the confirms that send another are aria-disabled, not disabled, so
  // they keep focus.
  async function perform(action: () => Promise<unknown>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await action();
      await load();
    } catch (e) {
      setError(failure(e, 'common.failed'));
    } finally {
      setBusy(false);
    }
  }
  const groups = new Map<string, SavedEnvironment[]>();
  for (const item of items ?? []) {
    const repo = item.repo ?? '';
    groups.set(repo, [...(groups.get(repo) ?? []), item]);
  }
  const sorted = [...groups.entries()].sort(([a], [b]) => a.localeCompare(b));
  // The rows as shown, for the one that takes a removed row's place.
  const order = sorted.flatMap(([, environments]) => environments.map((item) => item.id));
  return (
    <SettingsPage
      title={t('settings.environments')}
      description={t('environment.description')}
      headingRef={heading}
      action={
        <button
          type="button"
          className="ui-button ui-button-secondary"
          disabled={items === null}
          onClick={() => setEditing(emptyEnvironment(''))}
        >
          {t('environment.new')}
        </button>
      }
    >
      <SettingsSection title={t('environment.everyProject')}>
        <SettingsGroup>
          <SettingsRow
            title={t('environment.globalVariables')}
            description={`${variableCount(t, globals.variables.length)} · ${t('environment.globalScope')}`}
          >
            <button
              type="button"
              className={ROW_BUTTON}
              disabled={items === null}
              onClick={() => setEditing(globals)}
            >
              {t('environment.edit')}
            </button>
          </SettingsRow>
        </SettingsGroup>
      </SettingsSection>

      {items === null && !error ? (
        <SettingsSection>
          <SettingsLoading>{t('environment.loading')}</SettingsLoading>
        </SettingsSection>
      ) : null}
      {items?.length === 0 ? (
        <SettingsSection>
          <SettingsGroup>
            <SettingsRow description={t('environment.empty')} />
          </SettingsGroup>
        </SettingsSection>
      ) : null}
      {sorted.map(([repo, environments]) => (
        <SettingsSection
          key={repo}
          title={
            <span className="break-all font-mono" title={repo}>
              {repo}
            </span>
          }
        >
          <SettingsGroup as="ul">
            {environments.map((item) => {
              const editable = item.can_edit !== false;
              const menu = rowActions(t, item, snapshotsEnabled);
              const test = testStatus(item, globals.revision);
              const confirm = (
                text: string,
                label: string,
                onCancel: () => void,
                onConfirm: () => void,
              ) => (
                <div className={`${DETAILS} flex flex-wrap items-center gap-2`}>
                  <p className="mr-auto text-sm leading-5 text-foreground">{text}</p>
                  <button type="button" className={ROW_GHOST} onClick={onCancel}>
                    {t('environment.cancel')}
                  </button>
                  <button
                    type="button"
                    className={`${ROW_HEIGHT} ui-button ui-button-held bg-status-error text-white hover:bg-status-error/90`}
                    aria-disabled={busy}
                    onClick={onConfirm}
                  >
                    {label}
                  </button>
                </div>
              );
              return (
                <li key={item.id} data-environment-row={item.id}>
                  <SettingsRow
                    mono
                    title={<RowTitle environment={item} />}
                    description={<RowDescription environment={item} snapshots={snapshotsEnabled} />}
                    details={
                      discarding === item.id ? (
                        confirm(
                          t('environment.snapshot.deleteConfirm', { name: item.name }),
                          t('environment.snapshot.delete'),
                          () => {
                            setDiscarding(null);
                            rowMenu(item.id)?.focus();
                          },
                          () =>
                            void perform(async () => {
                              await deleteEnvironmentSnapshot(item.id);
                              setDiscarding(null);
                              rowMenu(item.id)?.focus();
                            }),
                        )
                      ) : removing === item.id ? (
                        confirm(
                          t('environment.removeConfirm', { name: item.name }),
                          t('environment.remove'),
                          () => {
                            setRemoving(null);
                            rowMenu(item.id)?.focus();
                          },
                          () => {
                            // The row that takes its place, else the one before, else the heading.
                            const index = order.indexOf(item.id);
                            const next = order[index + 1] ?? order[index - 1];
                            void perform(async () => {
                              await deleteEnvironment(item.id, item.revision);
                              setRemoving(null);
                              (rowControl(next) ?? heading.current)?.focus();
                            });
                          },
                        )
                      ) : copying?.id === item.id ? (
                        <div className={`${DETAILS} space-y-3`}>
                          <div
                            className={`grid gap-3 ${teams.length ? 'sm:grid-cols-3' : 'sm:grid-cols-2'}`}
                          >
                            <label className="space-y-1 text-sm">
                              <span className="text-secondary">{t('environment.name')}</span>
                              <input
                                className="ui-input w-full"
                                value={copyName}
                                onChange={(e) => setCopyName(e.target.value)}
                              />
                            </label>
                            <label className="space-y-1 text-sm">
                              <span className="text-secondary">{t('environment.repository')}</span>
                              <Select
                                className="ui-input block w-full"
                                value={copyRepo}
                                onValueChange={setCopyRepo}
                                options={[...new Set([copyRepo, ...repos])].map((r) => ({
                                  value: r,
                                  label: r,
                                }))}
                              />
                            </label>
                            {teams.length ? (
                              <OwnerSelect
                                label={t('environment.copyTo')}
                                teams={teams}
                                value={copyTeam}
                                onChange={setCopyTeam}
                              />
                            ) : null}
                          </div>
                          <div className="flex flex-wrap items-center gap-2">
                            <p className="mr-auto max-w-lg text-pretty text-[13px] leading-5 text-secondary">
                              {t('environment.copySecrets')}
                            </p>
                            <button
                              type="button"
                              className={ROW_GHOST}
                              onClick={() => {
                                setCopying(null);
                                rowMenu(item.id)?.focus();
                              }}
                            >
                              {t('environment.cancel')}
                            </button>
                            <button
                              type="button"
                              className={`${ROW_HEIGHT} ui-button ui-button-primary ui-button-held`}
                              disabled={!copyName.trim()}
                              aria-disabled={busy}
                              onClick={() =>
                                void perform(async () => {
                                  // One key per distinct request, so a retry after a lost response
                                  // cannot make a second copy.
                                  const fingerprint = JSON.stringify([
                                    copying.id,
                                    copying.revision,
                                    copyRepo,
                                    copyName.trim(),
                                    copyTeam,
                                  ]);
                                  if (copyRequest.current?.fingerprint !== fingerprint)
                                    copyRequest.current = { fingerprint, key: crypto.randomUUID() };
                                  const copy = await copyEnvironment(
                                    copying.id,
                                    copying.revision,
                                    copyRepo,
                                    copyName,
                                    copyRequest.current.key,
                                    copyTeam || null,
                                  );
                                  copied.current = { from: copying.id, to: copy.id };
                                  setCopying(null);
                                  setEditing(copy);
                                })
                              }
                            >
                              {t('environment.copy')}
                            </button>
                          </div>
                        </div>
                      ) : null
                    }
                  >
                    <StatusText tone={STATUS_TONE[test.tone]}>{t(test.key)}</StatusText>
                    <button
                      type="button"
                      className={ROW_BUTTON}
                      aria-label={t(editable ? 'environment.editItem' : 'environment.viewItem', {
                        name: item.name,
                      })}
                      onClick={() => setEditing(item)}
                    >
                      {t(editable ? 'environment.edit' : 'environment.view')}
                    </button>
                    <RowMenu
                      vertical
                      label={t('environment.manageItem', { name: item.name })}
                      items={menu.map(({ action, label }) => ({
                        label,
                        destructive: action === 'remove',
                        onSelect: () => {
                          setRemoving(null);
                          setDiscarding(null);
                          setCopying(null);
                          if (action === 'copy') {
                            copyRequest.current = null;
                            setCopying(item);
                            setCopyName(t('environment.copyName', { name: item.name }));
                            setCopyRepo(item.repo ?? '');
                            setCopyTeam('');
                          } else if (action === 'default') {
                            void perform(() =>
                              setEnvironmentDefault(
                                item.repo!,
                                item.id,
                                item.default_revision ?? 0,
                              ),
                            );
                          } else if (action === 'rebuild') {
                            void perform(() => rebuildEnvironmentSnapshot(item.id));
                          } else if (action === 'discard') {
                            setDiscarding(item.id);
                          } else {
                            setRemoving(item.id);
                          }
                        },
                      }))}
                    />
                  </SettingsRow>
                </li>
              );
            })}
          </SettingsGroup>
        </SettingsSection>
      ))}
      {error ? (
        <ErrorText role="alert" className="mt-4 text-[13px] leading-5">
          {say(t, error)}
        </ErrorText>
      ) : null}
      {editing ? (
        <EnvironmentDialog
          initial={editing}
          globals={globals}
          repos={repos}
          teams={teams}
          snapshotsEnabled={snapshotsEnabled}
          onSaved={(next) => {
            if (next.repo === null) setGlobals(next);
            void load().catch(() => {});
          }}
          onClose={() => {
            setEditing(null);
            // A test run in the editor changes the row's result, and a pass can queue a prebuild.
            void load().catch(() => {});
          }}
        />
      ) : null}
    </SettingsPage>
  );
}
