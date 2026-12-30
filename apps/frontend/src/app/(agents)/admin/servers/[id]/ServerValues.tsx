'use client';

import { useRouter } from 'next/navigation';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MutableRefObject,
  type ReactNode,
} from 'react';
import { flushSync } from 'react-dom';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import type { Save, SettingField, ValueRef } from '@/components/features/admin/values/types';
import { useValueEditor } from '@/components/features/admin/values/useValueEditor';
import { ValueEditing } from '@/components/features/admin/values/ValueEditing';
import { idOf } from '@/components/features/admin/values/words';
import { saveConfiguration, type Configuration } from '@/lib/api/adminConfiguration';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAdminView } from '../../adminKept';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import { computeServers, runnerPool } from '../../reads/servers';
import { configuration as configurationRead } from '../../reads/settings';
import { hasSettings, SERVER_TABS, serverHref, type ServerTab } from '../../serverName';
import { appliesIn, governorOf, type ServerChoices } from '../../settings/catalogue';
import { configurationSave } from '../../settings/configurationSave';
import { SettingHistoryProvider } from '../../settings/SettingHistoryProvider';
import { useUnfolded } from '../../settings/SubjectGroups';
import { useWanted, type Wanted } from '../../settings/useWanted';
import { accessDenied } from '../../shared';
import { useAdminRead } from '../../useAdminRead';
import { isAboutTheEnd, refusedTogether, SAVING_THE_LEASE } from './leaseRules';
import type { OneServer, ServerNode } from './oneServer';
import { NO_SETTINGS, settingsOf, type ServerSettings } from './serverSettings';
import { TABS_LABEL } from './tabs';
import { useLinkedEdits } from './useLinkedEdits';

export interface ServerValuesProps {
  server: OneServer;
  nodes: ServerNode[];
  /** The machine that is shown. */
  node: ServerNode | undefined;
  onNode: (name: string) => void;
  /** What the address names the server by. */
  address: string;
  tab: ServerTab;
  pool: RunnerPool;
  inventory: ServerInventory;
  /** Keeps the names of what is not saved, for when the server is gone and this with it. */
  unsaved: MutableRefObject<string[]>;
}

/** Saves, and reads what this page shows of it again before it answers. */
function useServerSave(
  { server, nodes, pool, inventory }: ServerValuesProps,
  configuration: Configuration | null,
) {
  const account = useSignedInAccount();
  const mounted = useMountedRef();
  const latest = useRef({ server, nodes, pool, inventory, configuration });
  latest.current = { server, nodes, pool, inventory, configuration };

  /** The settings of this server as they are saved now, for the page too. */
  const readAgain = useCallback(async (): Promise<ServerSettings> => {
    const [{ pool: next }, servers] = await Promise.all([
      runnerPool.reread(account),
      computeServers.reread(account),
    ]);
    const { server: shown, nodes: machines, configuration: known } = latest.current;
    // On the page before this answers: after Undo the focus goes to the row where it stands then.
    flushSync(() => {
      latest.current.pool.keep(next);
      latest.current.inventory.keepInventory(servers);
    });
    if (!known) return NO_SETTINGS;
    return settingsOf(known, {
      name: shown.name,
      nodes: machines.flatMap((one) => {
        const host = next.hosts.find((item) => item.host === one.host.host);
        return host ? [{ ...one, host }] : [];
      }),
      allocation: servers.allocations.find(({ id }) => id === shown.allocation?.id) ?? null,
      everyServer: next.host_settings,
    });
  }, [account]);

  const save = useMemo(() => {
    const current = async () =>
      latest.current.configuration ?? (await configurationRead.read(account));
    return configurationSave({
      current,
      // The values are read with the servers; what the settings are stays as it is.
      readAgain: () => readAgain().then(current),
      send: async (change) => {
        try {
          return await saveConfiguration(change);
        } catch (cause) {
          if (accessDenied(cause) && mounted.current) latest.current.pool.deny();
          throw cause;
        }
      },
    });
  }, [account, readAgain, mounted]);
  return { save, readAgain };
}

/** Why a setting that was changed is not one of the server's any more. */
function whyGone({ host, allocation: lease }: SettingField, { server, nodes }: ServerValuesProps) {
  if (host && !nodes.some((node) => node.host.host === host)) {
    const machine = nodes.find(({ members }) => members.some((one) => one.host === host));
    return machine
      ? `This page has the settings of ${machine.host.host} now.`
      : `${host} is not part of this server any more.`;
  }
  if (!lease || lease === server.allocation?.id) return undefined;
  return server.allocation
    ? 'The server has another lease now.'
    : 'The server has no lease any more.';
}

const tabOf = ({ document }: Wanted) => (document === 'lease' ? 'lease' : 'settings');

/** Every setting of the server and its lease in one editor, whichever tab is on screen. */
function useServerValuesState(props: ServerValuesProps) {
  const { server, nodes, node, onNode, address, tab, pool } = props;
  const definitions = useAdminRead(useAdminView(configurationRead), 0, pool.deny);
  const { data: configuration } = definitions;
  const everyServer = pool.pool?.hostSettings;
  const { name, allocation } = server;
  const settings = useMemo(
    () =>
      configuration
        ? settingsOf(configuration, { name, nodes, allocation, everyServer: everyServer ?? {} })
        : NO_SETTINGS,
    [configuration, name, nodes, allocation, everyServer],
  );
  const { catalogue, saved } = settings;
  const savedOf = useCallback(
    (field: SettingField) => saved.get(idOf(field)) ?? { value: field.default, revision: 0 },
    [saved],
  );

  const router = useRouter();
  const { wanted, want, arrived, land } = useWanted();
  const folds = useUnfolded();
  const { unfold } = folds;
  const lead = (field: SettingField) => {
    const place = tabOf(field);
    const machine = nodes.find(({ host }) => host.host === field.host);
    if (machine) onNode(machine.name);
    if (place !== tab) router.push(serverHref(address, place));
    want(field);
  };

  const { save: send, readAgain: readValues } = useServerSave(props, configuration);
  const [unread, setUnread] = useState<string | null>(null);
  const { deny } = pool;
  const readAgain = useCallback(async () => {
    try {
      const now = await readValues();
      setUnread(null);
      return now;
    } catch (cause) {
      if (accessDenied(cause)) deny();
      setUnread(getErrorMessage(cause));
      throw cause;
    }
  }, [readValues, deny]);
  const latest = useRef(settings);
  latest.current = settings;
  /** A setting that follows every server again, or did until now, stands in another group then. */
  const save = useCallback<Save>(
    async (changes, note) => {
      const outcome = await send(changes, note);
      if ('saved' in outcome) {
        const moved = new Set(changes.map(idOf));
        const groups = [...latest.current.nodes.values()].flatMap(({ shared }) => shared);
        flushSync(() => {
          for (const { title, fields } of groups)
            if (fields.some((field) => moved.has(idOf(field)))) unfold(title, true);
        });
      }
      return outcome;
    },
    [send, unfold],
  );

  const editor = useValueEditor({
    fields: catalogue.fields,
    savedOf,
    save,
    readAgain: async (field) => {
      const now = (await readAgain()).saved.get(idOf(field));
      if (!now) throw new Error('The server is gone.');
      return now;
    },
    applies: (field, valueOf) => appliesIn(catalogue, field, valueOf),
    governor: (field, valueOf) => governorOf(catalogue, field, valueOf),
    whyGone: (field) => whyGone(field, props),
    check: (changes) => refusedTogether(settings, changes),
    onShow: (field) => {
      arrived();
      lead(field);
    },
  });

  const linked = useLinkedEdits(editor, catalogue.fields, savedOf);

  const reveal = (key: string) => {
    const field = catalogue.fields.find(
      (one) => one.key === key && (!one.host || one.host === node?.host.host),
    );
    if (field) lead(governorOf(catalogue, field, editor.valueOf) ?? field);
  };
  const led = useRef(wanted);
  led.current = wanted;
  // Another tab is another address. A setting on it may have led there.
  useEffect(() => {
    if (!led.current || tabOf(led.current) !== tab) arrived();
  }, [arrived, tab]);
  useAddressedSetting(reveal, hasSettings(tab) && catalogue.fields.length > 0, tab);

  return {
    ...settings,
    /** Whether something of the lease is not saved. */
    leaseChanged: editor.unsaved.some(({ change }) => isOfLease(change)),
    /** Why the settings are not here, or are from before. */
    failed: definitions.error,
    loading: configuration === null && definitions.error === null,
    retry: definitions.retry,
    readAgain,
    /** Why the values could not be read again. */
    unread,
    savedOf,
    editor: { ...editor, ...linked },
    wanted,
    land,
    folds,
  };
}

/** Brings the setting that the address names on screen. */
function useAddressedSetting(reveal: (key: string) => void, ready: boolean, tab: ServerTab) {
  const latest = useRef(reveal);
  latest.current = reveal;
  useEffect(() => {
    if (!ready) return undefined;
    const show = () => {
      const key = window.location.hash.slice(1);
      if (/^[a-z0-9_.]+$/.test(key)) latest.current(key);
    };
    show();
    window.addEventListener('hashchange', show);
    return () => window.removeEventListener('hashchange', show);
  }, [ready, tab]);
}

export type ServerValuesState = ReturnType<typeof useServerValuesState>;

const Values = createContext<ServerValuesState | null>(null);

export function useServerValues(): ServerValuesState {
  const values = useContext(Values);
  if (!values) throw new Error('The settings of a server are shown on its page.');
  return values;
}

const isOfLease = ({ document }: ValueRef) => document === 'lease';

/** No setting of one server names a server. */
const NO_SERVERS: ServerChoices = { names: new Map(), available: null };

/** Gives the focus to the tab that is shown. */
const focusTab = () =>
  document
    .querySelector<HTMLElement>(`nav[aria-label="${TABS_LABEL}"] [aria-current="page"]`)
    ?.focus({ preventScroll: true });

/**
 * Holds what is entered on the tabs of one server, with the bar that saves it. The tabs are its
 * children, which are not drawn again as something is typed.
 */
export function ServerValues({ children, ...props }: ServerValuesProps & { children: ReactNode }) {
  const values = useServerValuesState(props);
  const { address, unsaved, pool } = props;
  const { editor, unread } = values;
  useEffect(() => {
    unsaved.current = [...editor.unsaved, ...editor.leftOut].map(({ field }) => field.label);
  });
  return (
    <Values.Provider value={values}>
      <SettingHistoryProvider
        settings={{ ...values, failed: unread }}
        servers={NO_SERVERS}
        onDenied={pool.deny}
      >
        {children}
      </SettingHistoryProvider>
      <div className="max-w-[46rem]">
        <ValueEditing
          editor={editor}
          takesNote
          remark={(changes) => (changes.some(isAboutTheEnd) ? SAVING_THE_LEASE : null)}
          inside={(pathname) => SERVER_TABS.some((tab) => serverHref(address, tab) === pathname)}
          onNoneShown={focusTab}
        />
      </div>
    </Values.Provider>
  );
}
