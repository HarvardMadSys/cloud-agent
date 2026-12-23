'use client';

import { useMemo, useRef, useState, type RefObject } from 'react';

import { FIELD_LABEL } from '@/components/ui/FormField';
import type { RuntimeUpgradeItem, RuntimeVersions } from '@/lib/api/adminRuntimeUpgrades';
import { Select } from '@/components/ui/Select';
import type { SelectItem } from '@/components/ui/selectModel';
import { ErrorText } from '@/components/ui/ErrorText';
import { EmptyState } from '@/components/ui/EmptyState';
import { Section } from '@/components/ui/Section';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import DinoProgress from './DinoProgress';
import { ReviewChangesDialog, type ReviewOutcome } from './ReviewChangesDialog';
import { useReview } from './ReviewedEditing';
import type { NamedHost } from '../hosts/HostSettings';

const AGENT_NAMES: Record<string, string> = {
  'claude-code': 'Claude Code',
  codex: 'Codex',
  pi: 'pi',
  opencode: 'OpenCode',
  kilo: 'Kilo Code',
  grok: 'Grok Build',
  muse: 'Muse Code',
  antigravity: 'Antigravity',
};

export function agentName(runtime: string): string {
  return AGENT_NAMES[runtime] ?? runtime;
}

const NAMED_SERVERS = 2;

/**
 * Each server runs its own image's default, so the label names a version only when every server
 * agrees.
 */
function defaultLabel(servers: NamedHost[], runtime: string, release: boolean): string {
  // No image carries a vendor's release: without a version it does not run.
  if (release) return 'Not installed';
  const versions = new Set(
    servers.flatMap(({ host }) => {
      const version = host.runtime_versions?.[runtime];
      return version ? [version] : [];
    }),
  );
  if (versions.size === 1) return `Server default (${[...versions][0]})`;
  if (versions.size > 1) return 'Server default (varies by server)';
  return 'Server default';
}

function versionOptions(versions: string[]) {
  return versions.map((version) => ({ value: version, label: version }));
}

function versionChoices(versions: string[], toDownload: string[], from: string): SelectItem[] {
  if (toDownload.length === 0) return versionOptions(versions);
  const download = { label: `Download from ${from}`, options: versionOptions(toDownload) };
  // A vendor's release is on no server until it is installed.
  if (versions.length === 0) return [download];
  return [{ label: 'On servers', options: versionOptions(versions) }, download];
}

/**
 * Servers whose image lacks a version, with what their new sandboxes run instead: a server that
 * cannot serve the selection falls back to its own default (`resolve_runtime_version`).
 */
function lacking(servers: NamedHost[], runtime: string, version: string) {
  return servers.flatMap(({ name, host }) =>
    (host.runtime_versions_available?.[runtime] ?? []).includes(version)
      ? []
      : [{ name, fallback: host.runtime_versions?.[runtime] ?? null }],
  );
}

type Missing = { name: string; fallback: string | null }[];

/** `release`: a vendor's release, which a server without it cannot run at all. */
function lackingLines(missing: Missing, pending: boolean, release: boolean): string[] {
  const verb = pending ? 'would use' : 'use';
  if (missing.length === 0) return [];
  if (release) {
    const where =
      missing.length > NAMED_SERVERS
        ? `${missing.length} servers`
        : missing.map(({ name }) => name).join(' and ');
    return [`Not yet on ${where}: new chats there cannot run it until it downloads.`];
  }
  if (missing.length > NAMED_SERVERS) {
    return [`Not on ${missing.length} servers: new sandboxes there ${verb} their default.`];
  }
  return missing.map(
    ({ name, fallback }) =>
      `Not on ${name}: new sandboxes there ${verb} ${fallback ?? 'its default'}.`,
  );
}

/**
 * The server refuses an update until every online server reports the saved package registry: a
 * version listed from one registry might not download from another.
 */
function RegistryWaitingNote({
  waitingOn,
  servers,
}: {
  waitingOn: string[];
  servers: NamedHost[];
}) {
  if (waitingOn.length === 0) return null;
  const names = new Map(servers.map(({ name, host }) => [host.host, name]));
  const who =
    waitingOn.length > NAMED_SERVERS
      ? `${waitingOn.length} servers`
      : waitingOn.map((host) => names.get(host) ?? host).join(' and ');
  return (
    <p className="mt-4 break-words text-sm leading-6 text-status-warning">
      Updates wait until every online server downloads from the saved agent package registry. Not
      yet: {who}.
    </p>
  );
}

/** When an update fails, new chats keep the version they had. */
export function UpdateControls({
  item,
  busy,
  waiting = false,
  onUpdate,
  onRollback,
}: {
  item: RuntimeUpgradeItem;
  busy: boolean;
  /** A server is not yet on the saved package registry: nothing can download. */
  waiting?: boolean;
  onUpdate: (runtime: string, version: string) => void;
  onRollback: (runtime: string, version: string | null) => void;
}) {
  const name = agentName(item.runtime);
  const upgrade = item.upgrade;
  const rollback = upgrade?.activated_at ? (
    <button
      type="button"
      disabled={busy}
      onClick={() => onRollback(item.runtime, upgrade.previous_version)}
      className="ui-button ui-button-secondary"
    >
      Roll back to {upgrade.previous_version ?? 'the server default'}
    </button>
  ) : null;

  if (upgrade?.state === 'downloading') {
    return (
      <DinoProgress
        progress={upgrade.progress}
        label={`Downloading ${name} ${upgrade.version} on every server`}
      />
    );
  }
  if (upgrade?.state === 'failed') {
    const kept = upgrade.activated_at
      ? ''
      : `; new chats still use ${item.current_version ?? 'their version'}`;
    const failure =
      upgrade.kind === 'selection'
        ? `Some servers could not download ${upgrade.version}; they start new chats on their own default.`
        : `Updating to ${upgrade.version} failed${kept}.`;
    return (
      <div className="mt-3 space-y-2">
        <ErrorText role="alert" className="break-words text-xs leading-5">
          {failure}
          {upgrade.error ? ` ${upgrade.error}` : ''}
        </ErrorText>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy || waiting}
            onClick={() => onUpdate(item.runtime, upgrade.version)}
            className="ui-button ui-button-primary"
          >
            Retry
          </button>
          {upgrade.kind !== 'selection' && rollback}
        </div>
      </div>
    );
  }
  const updated =
    upgrade?.state === 'updated' && item.current_version === upgrade.version ? upgrade : null;
  return (
    <div className="mt-3 space-y-2">
      {updated && (
        <p className="text-xs leading-5 text-status-success">
          Updated to {updated.version}. New chats use it; existing chats keep their version.
        </p>
      )}
      {item.update_available && item.latest_version ? (
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busy || waiting}
            onClick={() => onUpdate(item.runtime, item.latest_version as string)}
            className="ui-button ui-button-primary"
          >
            {item.source === 'release' && !item.current_version ? 'Install' : 'Update to'}{' '}
            {item.latest_version}
          </button>
          {rollback}
        </div>
      ) : (
        <>
          {item.latest_version && !updated && (
            <p className="text-xs leading-5 text-secondary">
              Up to date (latest {item.latest_version}).
            </p>
          )}
          {rollback && <div className="flex flex-wrap gap-2">{rollback}</div>}
        </>
      )}
      {item.latest_error && (
        <p className="break-words text-xs leading-5 text-secondary">
          Could not check for a newer version: {item.latest_error}
        </p>
      )}
    </div>
  );
}

/**
 * Every server downloads and checks the release first, and new sandboxes switch once all of them
 * have it.
 */
function downloadText(version: string, missing: number): string {
  const where =
    missing === 1 ? '1 server downloads and checks' : `${missing} servers download and check`;
  return `${where} ${version} first; new sandboxes switch once every server has it.`;
}

function versionLabel(
  version: string,
  servers: NamedHost[],
  runtime: string,
  release: boolean,
): string {
  return version || defaultLabel(servers, runtime, release);
}

interface VersionChange {
  runtime: string;
  from: string;
  to: string;
  note: string | null;
  run: () => Promise<ReviewOutcome>;
}

type SaveVersion = (runtime: string, version: string) => Promise<ReviewOutcome>;

const NOT_SAVED = async (): Promise<ReviewOutcome> => ({ saved: false });

/** npm, or the agent's own vendor. */
function downloadSource(update: RuntimeUpgradeItem | undefined): string {
  if (update?.source !== 'release') return 'npm';
  return update.publisher ?? 'its publisher';
}

function unavailableText(release: boolean): string {
  return release
    ? 'No server holds the saved version. New chats cannot run it until it downloads again.'
    : 'The saved version is no longer available. Servers use their installed default.';
}

function VersionRow({
  runtime,
  versions,
  servers,
  saved,
  busy,
  onChange,
  update,
  updateBusy,
  onUpdate,
  onReview,
  onRequestUpdate,
  onRequestRollback,
  releases,
  waiting,
}: {
  runtime: string;
  versions: string[];
  servers: NamedHost[];
  saved: string;
  busy: boolean;
  onChange: SaveVersion;
  update?: RuntimeUpgradeItem;
  updateBusy: boolean;
  onUpdate: SaveVersion;
  /** Opens the review of a change, which saves it once applied. */
  onReview: (change: VersionChange) => void;
  /** Asks to review an update or a rollback offered under the menu. */
  onRequestUpdate: (runtime: string, version: string) => void;
  onRequestRollback: (runtime: string, version: string | null) => void;
  releases?: RuntimeVersions;
  waiting: boolean;
}) {
  const [draft, setDraft] = useState(saved);
  // A vendor's own release, which no image carries.
  const release = update?.source === 'release';
  const unavailable = saved !== '' && !versions.includes(saved);
  const pending = draft !== saved;
  const shown = pending ? draft : saved;
  // A version no server has gets its own line below; a partial gap names servers.
  const missing = shown === '' || (!pending && unavailable) ? [] : lacking(servers, runtime, shown);
  // Releases no server has yet; the saved one keeps its own disabled line.
  const toDownload = (releases?.versions ?? []).filter(
    (version) => !versions.includes(version) && version !== saved,
  );
  // Any other agent can only pick what its servers already have.
  const downloads = update !== undefined && pending && draft !== '' && missing.length > 0;
  return (
    <form
      className="grid gap-x-8 gap-y-2 py-3.5 sm:grid-cols-[minmax(0,1fr)_minmax(0,22rem)] sm:items-start"
      onSubmit={(event) => {
        event.preventDefault();
        if (draft === saved) return;
        const download = async () => {
          const outcome = await onUpdate(runtime, draft);
          // The menu shows what new sandboxes use until the update switches them.
          if (outcome.saved) setDraft(saved);
          return outcome;
        };
        const run = downloads ? download : () => onChange(runtime, draft);
        onReview({
          runtime,
          from: versionLabel(saved, servers, runtime, release),
          to: versionLabel(draft, servers, runtime, release),
          note: downloads
            ? downloadText(draft, missing.length)
            : lackingLines(missing, true, release).join(' ') || null,
          run,
        });
      }}
    >
      <div className="min-w-0">
        <label htmlFor={`agent-version-${runtime}`} className={FIELD_LABEL}>
          {agentName(runtime)}
        </label>
        {unavailable && !pending && (
          <p className="mt-2 text-xs leading-5 text-status-warning">{unavailableText(release)}</p>
        )}
        {downloads ? (
          <p className="mt-2 text-xs leading-5 text-secondary">
            {downloadText(draft, missing.length)}
          </p>
        ) : (
          lackingLines(missing, pending, release).map((line) => (
            <p key={line} className="mt-2 break-words text-xs leading-5 text-status-warning">
              {line}
            </p>
          ))
        )}
        {releases?.deprecated && (
          <p className="mt-2 break-words text-xs leading-5 text-secondary">
            npm marks this package deprecated: {releases.deprecated}
          </p>
        )}
        {releases?.error && !update?.latest_error && (
          <p className="mt-2 break-words text-xs leading-5 text-secondary">
            Could not list npm releases: {releases.error}
          </p>
        )}
      </div>
      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <Select
            id={`agent-version-${runtime}`}
            disabled={busy}
            value={draft}
            onValueChange={setDraft}
            className="ui-input min-w-0 flex-1 disabled:cursor-not-allowed disabled:opacity-50"
            options={[
              { value: '', label: defaultLabel(servers, runtime, release) },
              ...(unavailable
                ? [{ value: saved, label: `${saved} (unavailable)`, disabled: true }]
                : []),
              ...versionChoices(versions, toDownload, downloadSource(update)),
            ]}
          />
          <button
            type="submit"
            disabled={busy || (downloads && (updateBusy || waiting)) || draft === saved}
            className="ui-button ui-button-primary min-w-16 shrink-0"
          >
            Review change
          </button>
        </div>
        {pending && <p className="mt-2 text-xs text-secondary">Unsaved change</p>}
      </div>
      {update && (
        <div className="min-w-0 sm:col-span-2">
          <UpdateControls
            item={update}
            busy={busy || updateBusy}
            waiting={waiting}
            onUpdate={onRequestUpdate}
            onRollback={onRequestRollback}
          />
        </div>
      )}
    </form>
  );
}

/** Focus goes back to the agent's menu, which a saved change draws anew. */
function useVersionReview() {
  const review = useReview<() => Promise<ReviewOutcome>>();
  const focusId = useRef('');
  const returnFocus = useMemo<RefObject<HTMLElement>>(
    () => ({
      get current() {
        return document.getElementById(focusId.current);
      },
    }),
    [],
  );
  const ask = ({ runtime, from, to, note, run }: VersionChange) => {
    focusId.current = `agent-version-${runtime}`;
    review.open([{ key: runtime, label: agentName(runtime), current: from, next: to, note }], run);
  };
  const dialog = (busy: boolean) =>
    review.review && (
      <ReviewChangesDialog
        rows={review.review.rows}
        busy={busy || review.applying}
        refusal={review.refusal}
        description="New sandboxes use the new version. Chats that already started keep theirs. Check the change before applying."
        onClose={review.close}
        onConfirm={() => void review.apply((run) => run())}
        returnFocus={returnFocus}
      />
    );
  return { ask, dialog };
}

export default function AgentVersions({
  menu,
  servers,
  selected,
  busy,
  onChange,
  updates = null,
  registryWaitingOn = [],
  updateBusy = false,
  updateError = null,
  onUpdate = NOT_SAVED,
  onRollback = NOT_SAVED,
  releases = {},
}: {
  menu: [string, string[]][];
  servers: NamedHost[];
  selected: Record<string, string>;
  busy: boolean;
  onChange: SaveVersion;
  updates?: RuntimeUpgradeItem[] | null;
  /** Host names of online servers not yet on the saved agent package registry. */
  registryWaitingOn?: string[];
  updateBusy?: boolean;
  updateError?: string | null;
  onUpdate?: SaveVersion;
  onRollback?: (runtime: string, version: string | null) => Promise<ReviewOutcome>;
  releases?: Record<string, RuntimeVersions>;
}) {
  const updateFor = new Map((updates ?? []).map((item) => [item.runtime, item]));
  const isRelease = (runtime: string) => updateFor.get(runtime)?.source === 'release';
  const review = useVersionReview();
  const current = (runtime: string) =>
    versionLabel(selected[runtime] ?? '', servers, runtime, isRelease(runtime));
  const requestUpdate = (runtime: string, version: string) =>
    review.ask({
      runtime,
      from: current(runtime),
      to: version,
      note: `Every server downloads and checks ${version} first; new sandboxes switch once every server has it.`,
      run: () => onUpdate(runtime, version),
    });
  const requestRollback = (runtime: string, version: string | null) =>
    review.ask({
      runtime,
      from: current(runtime),
      to: versionLabel(version ?? '', servers, runtime, isRelease(runtime)),
      note: null,
      run: () => onRollback(runtime, version),
    });
  // Keep a saved selection visible if the last server offering it goes away.
  const entries = new Map(menu);
  for (const runtime of Object.keys(selected)) {
    if (!entries.has(runtime)) entries.set(runtime, []);
  }
  const installedRuntimes = new Set([
    ...entries.keys(),
    ...servers.flatMap(({ host }) => Object.keys(host.runtime_versions ?? {})),
  ]);
  // A vendor's release is on no server until an admin installs it here.
  if (entries.size > 0) {
    for (const item of updates ?? []) {
      if (item.source === 'release' && !entries.has(item.runtime)) entries.set(item.runtime, []);
    }
  }
  return (
    <section aria-label="Agent versions">
      <Section
        level={3}
        ruled={false}
        title="Default versions"
        description="Update an agent, or pick any release for new sandboxes."
      >
        {updateError && (
          <ErrorText role="alert" className="mt-4 break-words text-sm">
            {updateError}
          </ErrorText>
        )}
        <RegistryWaitingNote waitingOn={registryWaitingOn} servers={servers} />
        {entries.size === 0 ? (
          <EmptyState className="py-4 text-sm">
            No server has reported available versions yet.
          </EmptyState>
        ) : (
          <div className="divide-y divide-border/60 border-t border-border">
            {[...entries]
              .sort(([a], [b]) => a.localeCompare(b))
              .map(([runtime, versions]) => (
                <VersionRow
                  key={`${runtime}:${selected[runtime] ?? ''}`}
                  runtime={runtime}
                  versions={versions}
                  servers={servers}
                  saved={selected[runtime] ?? ''}
                  busy={busy}
                  onChange={onChange}
                  update={updateFor.get(runtime)}
                  updateBusy={updateBusy}
                  onUpdate={onUpdate}
                  onReview={review.ask}
                  onRequestUpdate={requestUpdate}
                  onRequestRollback={requestRollback}
                  releases={releases[runtime]}
                  // A vendor's release does not come from the package registry.
                  waiting={!isRelease(runtime) && registryWaitingOn.length > 0}
                />
              ))}
          </div>
        )}
      </Section>
      <Section
        level={3}
        ruled={false}
        title="Installed versions"
        description="Review the versions installed on each server."
        className="mt-9"
      >
        {servers.length === 0 ? (
          <EmptyState className="py-4 text-sm">
            No active servers have reported versions yet.
          </EmptyState>
        ) : (
          <TableScroll label="Agent versions table">
            <table className={DATA_TABLE}>
              <caption className="sr-only">Agent versions installed on each server</caption>
              <thead>
                <tr>
                  <th scope="col" className={DATA_TH}>
                    Server
                  </th>
                  <th scope="col" className={DATA_TH}>
                    Agent
                  </th>
                  <th scope="col" className={DATA_TH}>
                    Default
                  </th>
                  <th scope="col" className={DATA_TH}>
                    Available versions
                  </th>
                </tr>
              </thead>
              <tbody>
                {servers.flatMap(({ name, host }) =>
                  [...installedRuntimes].sort().map((runtime) => (
                    <tr key={`${host.host}:${runtime}`} className={DATA_ROW}>
                      <th scope="row" className={`${DATA_TD} font-medium`}>
                        {name}
                      </th>
                      <td className={DATA_TD}>{agentName(runtime)}</td>
                      <td className={DATA_TD}>
                        {host.runtime_versions?.[runtime] ??
                          (isRelease(runtime) ? 'None' : 'Not reported')}
                      </td>
                      <td className={DATA_TD}>
                        {host.runtime_versions_available?.[runtime]?.join(', ') || 'Not reported'}
                      </td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </TableScroll>
        )}
      </Section>
      {review.dialog(busy || updateBusy)}
    </section>
  );
}
