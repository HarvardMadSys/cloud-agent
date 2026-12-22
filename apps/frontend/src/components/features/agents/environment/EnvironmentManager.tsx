'use client';

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import {
  MENU_POSITIONED,
  MENU_ROW,
  MENU_ROW_DESTRUCTIVE,
  MENU_ACTIONS,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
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
import { failure, say, type Message } from '@/lib/i18n/translate';
import { EnvironmentDialog } from './EnvironmentDialog';
import { OwnerSelect } from './OwnerSelect';
import {
  ACTIVE_STATES,
  Badge,
  SnapshotBadge,
  TeamBadge,
  TestBadge,
  variableCount,
} from './EnvironmentStatus';
import { ErrorText } from '@/components/ui/ErrorText';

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
 * The menu button of environment `id`'s row. It opens the row's copy form and
 * confirmations, so focus goes back to it when one of them closes.
 */
const rowMenu = (id: string | undefined) => rowControl(id, '[aria-haspopup="menu"]');

/** The less frequent things to do with an environment, behind one button per row. */
function RowMenu({
  name,
  actions,
  onAction,
}: {
  name: string;
  actions: { action: RowAction; label: string }[];
  onAction: (action: RowAction) => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 176, maxWidth: 240, preferredHeight: 160, maxHeight: 320 },
  });
  function close() {
    setOpen(false);
    trigger.current?.focus();
  }
  const label = t('environment.manageItem', { name });
  return (
    <div className="relative">
      <button
        ref={trigger}
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={popup.triggerKeyDown}
        className="ui-icon-button ui-button-ghost"
      >
        <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
          <circle cx="12" cy="5" r="1.75" />
          <circle cx="12" cy="12" r="1.75" />
          <circle cx="12" cy="19" r="1.75" />
        </svg>
      </button>
      {open ? (
        <div
          id={id}
          ref={menu}
          role="menu"
          aria-label={label}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-44`}
          onKeyDown={popup.onKeyDown}
        >
          {actions.map(({ action, label: text }) => (
            <button
              key={action}
              type="button"
              role="menuitem"
              tabIndex={-1}
              onClick={() => {
                close();
                onAction(action);
              }}
              className={action === 'remove' ? MENU_ROW_DESTRUCTIVE : MENU_ROW}
            >
              {text}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** The teams whose environments you may add and change: those you own or administer. */
async function editableTeams(): Promise<EnvironmentTeam[]> {
  const teams = await listTeams();
  return teams
    .filter((team) => team.role === 'owner' || team.role === 'admin')
    .map(({ id, name }) => ({ id, name }));
}

/**
 * The Environments card in My Settings: personal global variables, then each
 * repository's environments, your own and your teams'. Editing happens in
 * `EnvironmentDialog`; copying, removing and deleting a saved installation are
 * confirmed in place under their row. A team's environment is changed only by
 * its owner and admins; other members can view, test, copy and choose it.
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
  // A copy opens in the editor, and the button that made it is gone by then.
  // Once the editor closes, focus goes to the copy's row, or else to the menu
  // of the row it was copied from.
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
  // Only the most recently sent read may land: a poll sent before an action
  // must not put back the list that action changed.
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
  // While one request is out, the confirms that send another are marked
  // aria-disabled, not disabled, so they keep focus, and a press does nothing.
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
    <section aria-labelledby="settings-environments" className="ui-card mt-4 bg-surface p-3 sm:p-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1 basis-56">
          <h2
            id="settings-environments"
            ref={heading}
            tabIndex={-1}
            className="text-base font-semibold text-foreground focus:outline-none"
          >
            {t('environment.sectionTitle')}
          </h2>
          <p className="mt-1 max-w-2xl text-sm leading-6 text-secondary">
            {t('environment.description')}
          </p>
        </div>
        <button
          type="button"
          className="ui-button ui-button-primary min-h-9"
          disabled={items === null}
          onClick={() => setEditing(emptyEnvironment(''))}
        >
          <span aria-hidden="true">+</span>
          {t('environment.new')}
        </button>
      </div>

      <div className="mt-4 flex flex-wrap items-center gap-3 rounded-lg border border-border px-3 py-2.5">
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">{t('environment.globalVariables')}</p>
          <p className="text-xs text-secondary">
            {variableCount(t, globals.variables.length)} · {t('environment.globalScope')}
          </p>
        </div>
        <button
          type="button"
          className="ui-button ui-button-secondary"
          disabled={items === null}
          onClick={() => setEditing(globals)}
        >
          {t('environment.edit')}
        </button>
      </div>

      {items === null && !error ? (
        <p role="status" className="mt-4 text-sm text-muted">
          {t('environment.loading')}
        </p>
      ) : null}
      {items?.length === 0 ? (
        <p className="mt-4 rounded-lg border border-dashed border-border px-4 py-6 text-center text-sm text-secondary">
          {t('environment.empty')}
        </p>
      ) : null}
      {sorted.map(([repo, environments]) => (
        <div key={repo} className="mt-5">
          <h3 className="mb-1.5 truncate text-xs font-medium text-secondary" title={repo}>
            {repo}
          </h3>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {environments.map((item) => {
              const editable = item.can_edit !== false;
              const menu: { action: RowAction; label: string }[] = [
                { action: 'copy', label: t('environment.copy') },
              ];
              if (!item.is_default)
                menu.push({ action: 'default', label: t('environment.makeDefault') });
              // A team's snapshots and the environment itself are every
              // member's, so only its owner and admins change them.
              if (editable && snapshotsEnabled && item.setup_script)
                menu.push({ action: 'rebuild', label: t('environment.snapshot.rebuild') });
              if (editable && snapshotsEnabled && item.snapshot?.state === 'ready')
                menu.push({ action: 'discard', label: t('environment.snapshot.delete') });
              if (editable) menu.push({ action: 'remove', label: t('environment.remove') });
              return (
                <li key={item.id} data-environment-row={item.id}>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5">
                    <button
                      type="button"
                      className="group min-w-0 flex-1 text-left"
                      aria-label={t(editable ? 'environment.editItem' : 'environment.viewItem', {
                        name: item.name,
                      })}
                      onClick={() => setEditing(item)}
                    >
                      <span className="flex flex-wrap items-center gap-2">
                        <span className="truncate text-sm font-medium text-foreground group-hover:underline">
                          {item.name}
                        </span>
                        {item.team ? <TeamBadge name={item.team.name} /> : null}
                        {item.is_default ? (
                          <Badge tone="neutral" dot={false}>
                            {t('environment.default')}
                          </Badge>
                        ) : null}
                        <TestBadge environment={item} globalRevision={globals.revision} />
                        {snapshotsEnabled && item.setup_script ? (
                          <SnapshotBadge snapshot={item.snapshot} />
                        ) : null}
                      </span>
                      <span className="mt-0.5 block text-xs text-muted">
                        {variableCount(t, item.variables.length)} ·{' '}
                        {t('environment.versionLabel', { revision: item.revision })}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="ui-button ui-button-secondary"
                      onClick={() => setEditing(item)}
                    >
                      {t(editable ? 'environment.edit' : 'environment.view')}
                    </button>
                    <RowMenu
                      name={item.name}
                      actions={menu}
                      onAction={(action) => {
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
                            setEnvironmentDefault(item.repo!, item.id, item.default_revision ?? 0),
                          );
                        } else if (action === 'rebuild') {
                          void perform(() => rebuildEnvironmentSnapshot(item.id));
                        } else if (action === 'discard') {
                          setDiscarding(item.id);
                        } else {
                          setRemoving(item.id);
                        }
                      }}
                    />
                  </div>
                  {discarding === item.id ? (
                    <div className="flex flex-wrap items-center gap-2 border-t border-border bg-surface-muted/50 px-3 py-2.5">
                      <p className="mr-auto text-sm">
                        {t('environment.snapshot.deleteConfirm', { name: item.name })}
                      </p>
                      <button
                        type="button"
                        className="ui-button ui-button-ghost"
                        onClick={() => {
                          setDiscarding(null);
                          rowMenu(item.id)?.focus();
                        }}
                      >
                        {t('environment.cancel')}
                      </button>
                      <button
                        type="button"
                        className="ui-button ui-button-held bg-status-error text-white hover:bg-status-error/90"
                        aria-disabled={busy}
                        onClick={() =>
                          void perform(async () => {
                            await deleteEnvironmentSnapshot(item.id);
                            setDiscarding(null);
                            rowMenu(item.id)?.focus();
                          })
                        }
                      >
                        {t('environment.snapshot.delete')}
                      </button>
                    </div>
                  ) : null}
                  {removing === item.id ? (
                    <div className="flex flex-wrap items-center gap-2 border-t border-border bg-surface-muted/50 px-3 py-2.5">
                      <p className="mr-auto text-sm">
                        {t('environment.removeConfirm', { name: item.name })}
                      </p>
                      <button
                        type="button"
                        className="ui-button ui-button-ghost"
                        onClick={() => {
                          setRemoving(null);
                          rowMenu(item.id)?.focus();
                        }}
                      >
                        {t('environment.cancel')}
                      </button>
                      <button
                        type="button"
                        className="ui-button ui-button-held bg-status-error text-white hover:bg-status-error/90"
                        aria-disabled={busy}
                        onClick={() => {
                          // The row that takes its place, else the one before,
                          // else the list's heading.
                          const index = order.indexOf(item.id);
                          const next = order[index + 1] ?? order[index - 1];
                          void perform(async () => {
                            await deleteEnvironment(item.id, item.revision);
                            setRemoving(null);
                            (rowControl(next) ?? heading.current)?.focus();
                          });
                        }}
                      >
                        {t('environment.remove')}
                      </button>
                    </div>
                  ) : null}
                  {copying?.id === item.id ? (
                    <div className="space-y-2 border-t border-border bg-surface-muted/50 px-3 py-3">
                      <div
                        className={`grid gap-2 ${teams.length ? 'sm:grid-cols-3' : 'sm:grid-cols-2'}`}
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
                      <p className="text-xs text-secondary">{t('environment.copySecrets')}</p>
                      <div className="flex justify-end gap-2">
                        <button
                          type="button"
                          className="ui-button ui-button-ghost"
                          onClick={() => {
                            setCopying(null);
                            rowMenu(item.id)?.focus();
                          }}
                        >
                          {t('environment.cancel')}
                        </button>
                        <button
                          type="button"
                          className="ui-button ui-button-primary ui-button-held"
                          disabled={!copyName.trim()}
                          aria-disabled={busy}
                          onClick={() =>
                            void perform(async () => {
                              // One key per distinct request, so a retry after
                              // a lost response cannot make a second copy.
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
                  ) : null}
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      {error ? (
        <ErrorText role="alert" className="mt-3 text-sm">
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
            // A test run in the editor saves nothing, but changes the row's
            // test result, and a pass can queue a prebuild.
            void load().catch(() => {});
          }}
        />
      ) : null}
    </section>
  );
}
