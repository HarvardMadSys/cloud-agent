'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useReadSiteAgain } from '@/components/providers/SiteConfigProvider';
import type { Change, Save, SettingField } from '@/components/features/admin/values/types';
import { useValueEditor } from '@/components/features/admin/values/useValueEditor';
import { idOf } from '@/components/features/admin/values/words';
import { saveConfiguration, type Configuration } from '@/lib/api/adminConfiguration';
import { useLoadWhen } from '@/lib/onDemand';
import { useMountedRef } from '@/lib/useMountedRef';
import { usePoll } from '@/lib/usePoll';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange, useAdminView, type AdminView } from '../adminKept';
import { settingsChanged, settingsChangeFailed } from '../adminReads';
import { configuration as configurationRead, recentSaves } from '../reads/settings';
import { accessDenied } from '../shared';
import {
  appliesIn,
  catalogueOf,
  fieldsOf,
  governorOf,
  savedIn,
  secretsToEnterAgain,
  type Catalogue,
  type ServerChoices,
  type Subject,
} from './catalogue';
import type { ConfigurationStore } from './configurationSave';
import { domainsRefused } from './domainEntries';
import {
  accountWith,
  keepsDefaults,
  poolField,
  unfitTogether,
  type NeedsOfPool,
} from './poolRules';
import { setupConfiguration } from './setupReads';

const POLL_MS = 30_000;
/** Among how many of the newest saves of a document one is looked for whose answer was lost. */
const LOOKED_THROUGH = 10;
const NOTHING: Catalogue = {
  subjects: [],
  fields: [],
  ofOneServer: [],
  definitions: new Map(),
  when: new Map(),
  defaultsIn: new Map(),
};

/** What sends a save and reads its answer. It comes with the first change, as the review does. */
const saving = () => import('./configurationSave');
const SAVING = { load: () => saving().then(noop) };
const NOT_SENT =
  'Nothing was saved, because a part of this page could not be loaded. ' +
  'Check your connection, or reload the page.';

function saveIn(store: ConfigurationStore): Save {
  return async (changes, note) => {
    const code = await saving().catch(() => null);
    return code ? code.configurationSave(store)(changes, note) : { failed: NOT_SENT };
  };
}

/** What a recovery token reads is kept nowhere: it goes with the page. */
function setupView(token: string): AdminView<Configuration> {
  const read = () => setupConfiguration(token);
  return { last: () => null, read, reread: read, keep: () => undefined };
}

/** The names and links of the site that `configuration` has, to tell them from others. */
const siteIn = ({ documents }: Configuration) =>
  JSON.stringify(
    Object.entries(documents.application?.settings ?? {})
      .filter(([key]) => key.startsWith('site.'))
      .map(([key, { value }]) => [key, value]),
  );

/**
 * Tells the app of new names and links of the site, whichever read of the settings brings them: the
 * one after a save, or a later one where the answer to that save was lost.
 */
function useSiteFollowed(first: Configuration | null) {
  const readSiteAgain = useReadSiteAgain();
  const known = useRef(first && siteIn(first));
  return useCallback(
    (read: Configuration) => {
      const [before, now] = [known.current, siteIn(read)];
      known.current = now;
      if (before === null || before === now) return;
      readSiteAgain().catch(() => {
        // The next read of the settings tries again.
        if (known.current === now) known.current = before;
      });
    },
    [readSiteAgain],
  );
}

/** The configuration, read at once and every half minute, and the way to save it. */
function useConfigurationRead(
  onDenied: (cause: unknown) => void,
  recoveryToken: string | undefined,
) {
  const account = useSignedInAccount();
  const kept = useAdminView(configurationRead);
  const view = useMemo(
    () => (recoveryToken ? setupView(recoveryToken) : kept),
    [recoveryToken, kept],
  );
  const mounted = useMountedRef();
  const [shown, setShown] = useState<{ data: Configuration; at: number } | null>(() => {
    const data = view.last();
    return data && { data, at: Date.now() };
  });
  const [failed, setFailed] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const latest = useRef<Configuration | null>(null);
  latest.current = shown?.data ?? null;
  /** The reads in the order they were sent: a late answer never replaces a newer one. */
  const order = useRef({ sent: 0, answered: 0 });
  const followSite = useSiteFollowed(latest.current);

  const take = useCallback(
    async (read: () => Promise<Configuration>) => {
      const mine = (order.current.sent += 1);
      const isNews = () => mounted.current && mine > order.current.answered;
      try {
        const data = await read();
        // Undo saves, and reads again, on any page.
        if (mine > order.current.answered) followSite(data);
        if (isNews()) {
          order.current.answered = mine;
          // The kept one is the same object where nothing has changed.
          setShown({ data: view.last() ?? data, at: Date.now() });
          setFailed(null);
        }
        return data;
      } catch (cause) {
        if (isNews()) {
          order.current.answered = mine;
          if (accessDenied(cause)) onDenied(cause);
          else setFailed(getErrorMessage(cause));
        }
        throw cause;
      }
    },
    [view, mounted, onDenied, followSite],
  );
  const load = useCallback(() => take(view.read).then(noop, noop), [take, view]);
  const retry = useCallback(async () => {
    setReading(true);
    await load();
    setReading(false);
  }, [load]);
  useEffect(() => void load(), [load]);
  usePoll(load, POLL_MS);
  useAgainAfterChange(() => void load());

  const readAgain = useCallback(() => take(view.reread), [take, view]);
  const recorded = useCallback(
    async (document: string) =>
      (await recentSaves.reread(account, LOOKED_THROUGH, document)).changes.map((change) => ({
        ...change,
        mine: account !== undefined && change.by?.actor_account_id === account,
      })),
    [account],
  );
  const save = useMemo(
    () =>
      saveIn({
        current: async () => latest.current ?? (await view.read()),
        readAgain,
        recorded: recoveryToken ? undefined : recorded,
        send: async (change) => {
          // Undo is still on screen after setup is locked, and the token goes with setup.
          if (recoveryToken && !mounted.current) throw new Error('Setup is locked.');
          try {
            const answer = await saveConfiguration(change, recoveryToken);
            // Whether or not its page is still open.
            if (!recoveryToken) settingsChanged(account);
            return answer;
          } catch (cause) {
            if (!recoveryToken) settingsChangeFailed(account, cause);
            if (accessDenied(cause) && mounted.current) onDenied(cause);
            throw cause;
          }
        },
      }),
    [account, view, readAgain, recorded, recoveryToken, mounted, onDenied],
  );

  return {
    configuration: shown?.data ?? null,
    readAt: shown?.at ?? 0,
    failed,
    reading,
    retry,
    readAgain,
    save,
  };
}
const noop = () => undefined;

/** A setting that a link, a refusal or the bar leads to, until its row has the focus. */
export type Wanted = Pick<SettingField, 'document' | 'key'>;

/**
 * Every setting of the deployment in one editor, whichever subject is on screen. `onSubject` brings
 * the subject of a setting on screen.
 */
export function useConfiguration({
  servers,
  needsOf,
  onDenied,
  onSubject,
  recoveryToken,
}: {
  servers: ServerChoices;
  /** What auto-scaling needs before it can be on, once the code for it is there. */
  needsOf: NeedsOfPool | undefined;
  onDenied: (cause: unknown) => void;
  onSubject: (subject: Subject) => void;
  /** For administrator setup, which has no session. */
  recoveryToken?: string;
}) {
  const read = useConfigurationRead(onDenied, recoveryToken);
  const { configuration, save } = read;
  const catalogue = useMemo(
    () => (configuration ? catalogueOf(configuration, servers) : NOTHING),
    [configuration, servers],
  );
  const saved = useMemo(
    () =>
      new Map(
        catalogue.fields.map((field) => [
          idOf(field),
          savedIn(configuration!, catalogue, servers, field),
        ]),
      ),
    [catalogue, configuration, servers],
  );
  const savedOf = useCallback(
    (field: SettingField) => saved.get(idOf(field)) ?? { value: field.default, revision: 0 },
    [saved],
  );
  const resolve = useMemo(
    () => poolField(catalogue, servers, (field) => savedOf(field).value, needsOf),
    [catalogue, servers, savedOf, needsOf],
  );
  const [wanted, setWanted] = useState<Wanted | null>(null);
  const show = (field: SettingField) => {
    const holds = (one: Subject) => fieldsOf(one).some((other) => idOf(other) === idOf(field));
    const subject = catalogue.subjects.find(holds);
    if (!subject) return;
    onSubject(subject);
    setWanted(field);
  };
  const editor = useValueEditor({
    fields: catalogue.fields,
    savedOf,
    save,
    readAgain: async (field) => savedIn(await read.readAgain(), catalogue, servers, field),
    // One that cannot be used is shown wherever it is, since it has to be replaced.
    applies: (field, valueOf) =>
      savedOf(field).problem !== undefined || appliesIn(catalogue, field, valueOf),
    resolve,
    keeper: keepsDefaults,
    along: (field, to) => accountWith(catalogue, (one) => savedOf(one).value, field, to),
    governor: (field, valueOf) => governorOf(catalogue, field, valueOf),
    check: (changes: Change[], valueOf) => ({
      ...domainsRefused(changes, catalogue),
      ...(configuration &&
        secretsToEnterAgain(new Set(changes.map(idOf)), configuration, catalogue)),
      ...unfitTogether(changes, catalogue, valueOf),
    }),
    onShow: show,
  });
  useLoadWhen(editor.unsaved.length > 0, SAVING);

  /**
   * Shows the setting `key`, or what it depends on where it does not apply. Auto-scaling has some
   * of the settings of new servers again: the one of `subject` comes before the others.
   */
  const reveal = (key: string, subject?: string | null) => {
    const named = catalogue.fields.filter((one) => one.key === key);
    const title = catalogue.subjects.find((one) => one.key === subject)?.title;
    const field = named.find(({ path }) => path[0] === title) ?? named[0];
    if (field) show(governorOf(catalogue, field, editor.valueOf) ?? field);
  };
  const found = useCallback(() => setWanted(null), []);

  const applying = new Map(editor.fields.map((field) => [idOf(field), field]));
  /** The setting to show for `field`: itself while it applies, else what to change first. */
  const insteadOf = (field: SettingField) =>
    applying.get(idOf(field)) ?? governorOf(catalogue, field, editor.valueOf);

  return { ...read, catalogue, savedOf, editor, insteadOf, reveal, wanted, found };
}

export type ConfigurationState = ReturnType<typeof useConfiguration>;
