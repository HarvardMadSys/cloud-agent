'use client';

import { ConfirmInline } from '@/components/ui/ConfirmInline';
import { FormField } from '@/components/ui/FormField';
import { ErrorText } from '@/components/ui/ErrorText';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { MovingRows } from '@/components/ui/MovingRows';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocale, useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import {
  SettingsGroup,
  SettingsLoading,
  SettingsRow,
  SettingsSection,
} from '@/components/features/settings/layout';
import { Badge } from '@/components/ui/Badge';
import { StatusText } from '@/components/ui/StatusText';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import { environments as environmentsRead } from '@/components/features/settings/settingsReads';
import { Button } from '@/components/ui/Button';
import { Select } from '@/components/ui/Select';
import { RowMenu } from '@/components/ui/RowMenu';
import { getAgentConfig } from '@/lib/api/agents';
import {
  copyEnvironment,
  deleteEnvironment,
  deleteEnvironmentSnapshot,
  rebuildEnvironmentSnapshot,
  setEnvironmentDefault,
} from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentTeam, ListedEnvironment } from '@/lib/api/environments';
import { listTeams } from '@/lib/api/teams';
import { failure, say, type Translator } from '@/lib/i18n/translate';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { useAction } from '@/lib/useAction';
import { usePoll } from '@/lib/usePoll';
import { useRefocus } from '@/lib/useRefocus';
import { emptyEnvironment, MAX_ENVIRONMENT_NAME } from './emptyEnvironment';
import { EnvironmentDialog } from './EnvironmentDialog';
import { OwnerSelect } from './OwnerSelect';
import { ACTIVE_STATES, snapshotStatus, testStatus, variableCount } from './EnvironmentStatus';

// A finger gets the full target.
const ROW_BUTTON = 'ui-button ui-button-secondary';
const ROW_GHOST = 'ui-button ui-button-ghost';
const DETAILS = 'border-t border-border/60 pt-3';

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

function rowActions(t: Translator, item: ListedEnvironment, snapshotsEnabled: boolean) {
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

/** The name the copy form suggests: "… copy", with the name cut to what the service accepts. */
function suggestedCopyName(t: Translator, name: string): string {
  const characters = [...name];
  let suggested = t('environment.copyName', { name });
  while (suggested.length > MAX_ENVIRONMENT_NAME && characters.pop())
    suggested = t('environment.copyName', { name: characters.join('').trimEnd() });
  return suggested;
}

/** Two tags can follow a name, and a row's own `badge` holds one. */
function RowTitle({ environment }: { environment: ListedEnvironment }) {
  const t = useT();
  const team = environment.team
    ? t('environment.teamBadge', { team: environment.team.name })
    : null;
  return (
    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className="min-w-0 break-words">{environment.name}</span>
      {environment.is_default || team ? (
        <span className="flex flex-wrap items-center gap-1.5 font-sans">
          {environment.is_default ? <Badge>{t('environment.default')}</Badge> : null}
          {team ? <Badge>{team}</Badge> : null}
        </span>
      ) : null}
    </span>
  );
}

function RowDescription({
  environment,
  snapshots,
}: {
  environment: ListedEnvironment;
  snapshots: boolean;
}) {
  const t = useT();
  const { locale } = useLocale();
  // An environment with nothing to install has nothing to prebuild.
  const snapshot =
    snapshots && environment.setup_script
      ? snapshotStatus(environment.snapshot, LOCALE_HTML_LANG[locale])
      : null;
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

/** Why the list could not be read, until it is. */
function Unread({
  failed,
  readAgain,
}: {
  failed: { cause: unknown } | null;
  readAgain: () => Promise<void>;
}) {
  const t = useT();
  const { busy, run } = useAction();
  if (!failed) return null;
  return (
    <RetryNotice
      className="mt-4 text-[13px] leading-5"
      message={say(t, failure(failed.cause, 'common.failed'))}
      busy={busy}
      onRetry={() => void run(readAgain)}
    />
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
  const account = useSignedInAccount();
  const [kept] = useState(() => environmentsRead.last(account));
  const [items, setItems] = useState<ListedEnvironment[] | null>(kept?.environments ?? null);
  const [globals, setGlobals] = useState(kept?.globals ?? emptyEnvironment(null));
  const [repos, setRepos] = useState<string[]>([]);
  const [editing, setEditing] = useState<EnvironmentConfig | null>(null);
  const { busy, error, run } = useAction<'copy'>((cause) =>
    say(t, failure(cause, 'common.failed')),
  );
  const [unread, setUnread] = useState<{ cause: unknown } | null>(null);
  const [copying, setCopying] = useState<ListedEnvironment | null>(null);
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
  const toHeading = useRefocus(heading, heading);
  const [removing, setRemoving] = useState<string | null>(null);
  const [discarding, setDiscarding] = useState<string | null>(null);
  const [snapshotsEnabled, setSnapshotsEnabled] = useState(Boolean(kept?.snapshots_enabled));
  // Only the most recently sent read may land: a poll sent before an action must not put back the
  // list that action changed.
  const latest = useRef(0);
  const load = useCallback(
    async ({ opening = false }: { opening?: boolean } = {}) => {
      const request = ++latest.current;
      try {
        const result = await (opening
          ? environmentsRead.read(account)
          : environmentsRead.reread(account));
        if (request !== latest.current) return;
        setItems(result.environments);
        setGlobals(result.globals);
        setSnapshotsEnabled(Boolean(result.snapshots_enabled));
        setUnread(null);
      } catch (e) {
        // A newer read is on its way and reports for itself.
        if (request === latest.current) throw e;
      }
    },
    [account],
  );
  // A snapshot builds, and a test runs, on some host for a few minutes; follow
  // them until they settle.
  const building = (items ?? []).some(
    (item) =>
      item.snapshot?.state === 'queued' ||
      item.snapshot?.state === 'building' ||
      ACTIVE_STATES.includes(item.latest_test?.state ?? ''),
  );
  usePoll(() => load(), building ? 10_000 : null);
  useEffect(() => {
    let active = true;
    void load({ opening: true }).catch((cause) => {
      if (active) setUnread({ cause });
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
  const perform = (action: () => Promise<unknown>, key?: 'copy') =>
    run(async () => {
      await action();
      await load().catch((cause) => setUnread({ cause }));
    }, key);
  const readAgain = () =>
    load().then(
      // Once the notice has gone, and Retry with it.
      () => toHeading([]),
      (cause) => setUnread({ cause }),
    );
  const groups = new Map<string, ListedEnvironment[]>();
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
            about={t('environment.globalDescription')}
            description={variableCount(t, globals.variables.length)}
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

      {items === null && !unread ? (
        <SettingsSection>
          <SettingsLoading>{t('environment.loading')}</SettingsLoading>
        </SettingsSection>
      ) : null}
      <MovingRows rows={items && sorted.map(([repo]) => repo)}>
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
            <SettingsGroup as="ul" rows={environments.map((item) => item.id)}>
              {environments.map((item) => {
                const editable = item.can_edit !== false;
                const menu = rowActions(t, item, snapshotsEnabled);
                const test = testStatus(item, globals.revision);
                return (
                  <li key={item.id} data-environment-row={item.id}>
                    <SettingsRow
                      mono
                      title={<RowTitle environment={item} />}
                      description={
                        <RowDescription environment={item} snapshots={snapshotsEnabled} />
                      }
                      details={
                        discarding === item.id ? (
                          <ConfirmInline
                            className={DETAILS}
                            title={t('environment.snapshot.deleteConfirm', { name: item.name })}
                            confirmLabel={t('environment.snapshot.delete')}
                            cancelLabel={t('environment.cancel')}
                            busy={busy !== false}
                            onCancel={() => {
                              setDiscarding(null);
                              rowMenu(item.id)?.focus();
                            }}
                            onConfirm={() =>
                              void perform(async () => {
                                await deleteEnvironmentSnapshot(item.id);
                                setDiscarding(null);
                                rowMenu(item.id)?.focus();
                              })
                            }
                          />
                        ) : removing === item.id ? (
                          <ConfirmInline
                            className={DETAILS}
                            title={t('environment.removeConfirm', { name: item.name })}
                            confirmLabel={t('environment.remove')}
                            cancelLabel={t('environment.cancel')}
                            busy={busy !== false}
                            onCancel={() => {
                              setRemoving(null);
                              rowMenu(item.id)?.focus();
                            }}
                            onConfirm={() => {
                              // The row that takes its place, else the one before, else the
                              // heading.
                              const index = order.indexOf(item.id);
                              const next = order[index + 1] ?? order[index - 1];
                              void perform(async () => {
                                await deleteEnvironment(item.id, item.revision);
                                setRemoving(null);
                                (rowControl(next) ?? heading.current)?.focus();
                              });
                            }}
                          />
                        ) : copying?.id === item.id ? (
                          <div className={`${DETAILS} space-y-3`}>
                            <div
                              className={`grid gap-3 ${teams.length ? 'sm:grid-cols-3' : 'sm:grid-cols-2'}`}
                            >
                              <FormField label={t('environment.name')}>
                                <input
                                  className="ui-input w-full"
                                  value={copyName}
                                  maxLength={MAX_ENVIRONMENT_NAME}
                                  onChange={(e) => setCopyName(e.target.value)}
                                />
                              </FormField>
                              <FormField label={t('environment.repository')}>
                                <Select
                                  className="ui-input block w-full"
                                  value={copyRepo}
                                  onValueChange={setCopyRepo}
                                  options={[...new Set([copyRepo, ...repos])].map((r) => ({
                                    value: r,
                                    label: r,
                                  }))}
                                />
                              </FormField>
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
                              <Button
                                look="primary"
                                disabled={!copyName.trim()}
                                busy={busy === 'copy'}
                                held={busy !== false}
                                onClick={() =>
                                  void perform(async () => {
                                    // One key per distinct request, so a retry after a lost
                                    // response cannot make a second copy.
                                    const fingerprint = JSON.stringify([
                                      copying.id,
                                      copying.revision,
                                      copyRepo,
                                      copyName.trim(),
                                      copyTeam,
                                    ]);
                                    if (copyRequest.current?.fingerprint !== fingerprint)
                                      copyRequest.current = {
                                        fingerprint,
                                        key: crypto.randomUUID(),
                                      };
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
                                  }, 'copy')
                                }
                              >
                                {t('environment.copy')}
                              </Button>
                            </div>
                          </div>
                        ) : null
                      }
                    >
                      <StatusText tone={test.tone}>{t(test.key)}</StatusText>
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
                              setCopyName(suggestedCopyName(t, item.name));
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
      </MovingRows>
      {error ? (
        <ErrorText role="alert" className="mt-4 text-[13px] leading-5">
          {error}
        </ErrorText>
      ) : null}
      <Unread failed={unread} readAgain={readAgain} />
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
