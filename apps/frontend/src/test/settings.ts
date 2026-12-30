import type { SettingPlace } from '@/lib/api/admin';
import type {
  ChangedSetting,
  Configuration,
  ConfigurationChange,
  ConfigurationHistory,
  SavedConfiguration,
  SettingChange,
  SettingsPageView,
  SettingState,
  SetupState,
} from '@/lib/api/adminConfiguration';

import serverSettings from './serverSettings.json';
import pages from './settingsPages.json';

/** What the control plane publishes. A test of the control plane keeps the file as it is. */
export const SETTINGS_PAGES = pages as unknown as SettingsPageView[];

/** What it publishes for the page of one server: its own settings, and those of its lease. */
export const SERVER_SETTINGS = serverSettings as unknown as Pick<Configuration, 'server' | 'lease'>;

type States = Record<string, Partial<SettingState>>;
type Saving = ConfigurationChange['documents'][number];
type Document = Saving['document'];
type Definition = SettingsPageView['groups'][number]['settings'][number];

const DEFINITIONS = SETTINGS_PAGES.flatMap(({ groups }) =>
  groups.flatMap(({ settings }) => settings),
);

/** `document/key` of every setting. */
export const SETTING_IDS = DEFINITIONS.map(({ document, key }) => `${document}/${key}`);

/** Of a deployment that needs nothing more. */
export const SET_UP: SetupState = { required: false, groups: [], bootstrap_missing: [] };

/** The default of a setting: the value of another document, where it has the one of that. */
const defaultIn = (states: States, { key, default: usual, default_from: from }: Definition) =>
  (from && states[`${from}/${key}`]?.value) ?? usual;

/** The pages as they are published while `states` is saved. */
const pagesOf = (states: States): SettingsPageView[] =>
  SETTINGS_PAGES.map((page) => ({
    ...page,
    groups: page.groups.map((group) => ({
      ...group,
      settings: group.settings.map((one) =>
        one.default_from ? { ...one, default: defaultIn(states, one) } : one,
      ),
    })),
  }));

/** Everything at its default but `states`, which are named `document/key`. */
export function configurationOf(
  states: States = {},
  documents: Record<string, object> = {},
  setup: SetupState = SET_UP,
): Configuration {
  const found: Record<string, { revision: number; settings: Record<string, SettingState> }> = {};
  for (const definition of DEFINITIONS) {
    const { document, key, secret, default_from: from } = definition;
    found[document] ??= { revision: 1, settings: {}, ...documents[document] };
    found[document].settings[key] = {
      ...(secret ? { configured: false } : { value: defaultIn(states, definition) }),
      // One that has the default of another document says so while it has no value of its own.
      ...(from && !(`${document}/${key}` in states) ? { follows_default: true } : {}),
      ...states[`${document}/${key}`],
    };
  }
  return {
    pages: pagesOf(states),
    ...SERVER_SETTINGS,
    documents: found,
    setup,
  } as Configuration;
}

/** Who saves elsewhere, as the audit trail tells it. */
export const ADA: NonNullable<SettingChange['by']> = {
  actor_type: 'admin',
  actor_id: 'admin:acc-ada',
  actor_account_id: 'acc-ada',
  actor_label: 'Ada Marsh',
  actor_deleted: false,
  actor_erased: false,
  actor_token: null,
};

/** Their records have the value of a default. Those of the other documents have none for it. */
const DEFAULTS_RECORDED = ['application', 'sandbox-archive'];
/** How much of a text the record holds. */
const RECORDED = 4096;
/** A value as the record has it: of a long text, the start alone. */
function recorded(value: unknown) {
  if (typeof value !== 'string' || value.length <= RECORDED)
    return { value, final: null, cut: null };
  const [start, length] = [value.slice(0, RECORDED), value.length];
  return {
    value: `${start}…`,
    final: 'Only the start of this text was recorded.',
    cut: { start, length },
  };
}

/** Reads and saves as the control plane does, one revision for every document. */
export function settingsServer(
  states: States = {},
  documents: Record<string, object> = {},
  setup: SetupState = SET_UP,
) {
  const saved = structuredClone(states);
  /** Of each document, newest first. */
  const records = new Map<string, SettingChange[]>();
  const revisions = new Map<string, number>();
  let saves = 0;
  const left = { setup };
  const read = () =>
    configurationOf(
      saved,
      Object.fromEntries(
        DEFINITIONS.map(({ document }) => [
          document,
          { ...documents[document], revision: revisions.get(document) ?? 1 },
        ]),
      ),
      left.setup,
    );
  const definitionOf = (document: string, key: string) => {
    const found = DEFINITIONS.find((one) => one.document === document && one.key === key)!;
    return { ...found, default: defaultIn(saved, found) };
  };
  const stateOf = (document: string, key: string) =>
    read().documents[document as 'application']?.settings[key];
  /** Nobody can tell of a secret. */
  const differs = (document: string, key: string, value: unknown) => {
    const { secret, default: usual } = definitionOf(document, key);
    const state = stateOf(document, key);
    if (secret) return value !== null || state?.configured;
    return state?.problem !== undefined || (value ?? usual) !== state?.value;
  };
  /** Who changed a setting after `reviewed`, unless it is again as it was then. */
  const changeOf = (document: string, key: string, reviewed: number) => {
    const since = (records.get(document) ?? []).filter(
      (one) => Number(one.revision) > reviewed && one.key === key,
    );
    const { secret } = definitionOf(document, key);
    const changed = since.length && (secret || differs(document, key, since.at(-1)?.previous));
    return changed ? { by: since[0].by!.actor_label!, at: since[0].at! } : undefined;
  };
  /** The same of one that another setting depends on, with its value then and now. */
  const related = (document: Document, key: string, reviewed: number) => {
    const by = changeOf(document, key, reviewed);
    if (!by) return [];
    const first = (records.get(document) ?? []).findLast(
      (one) => Number(one.revision) > reviewed && one.key === key,
    );
    const { default: usual } = definitionOf(document, key);
    const value = stateOf(document, key)!.value!;
    return [{ document, key, value, previous: first?.previous ?? usual ?? null, ...by }];
  };
  /** The changed defaults of new servers that auto-scaling would store, being turned on. */
  const defaultsChanged = ({ document, changes, defaults_revision: after }: Saving) => {
    if (document !== 'autoscaling' || changes.enabled !== true) return {};
    const own = (key: string) => `${document}/${key}` in saved || key in changes;
    const also = DEFINITIONS.filter((one) => one.default_from && !own(one.key)).flatMap(
      ({ key, default_from: from }) => related(from as Document, key, after ?? 0),
    );
    return also.length
      ? { also_changed: also, defaults_revision: revisions.get('compute') ?? 1 }
      : {};
  };
  /** What of `change` somebody else saved since it was reviewed, for which it is refused. */
  const changedSince = (change: ConfigurationChange): ChangedSetting[] =>
    change.documents.flatMap((sent) => {
      const { document, reviewed_revision: oldest, reviewed: own, changes } = sent;
      return Object.entries(changes).flatMap(([key, value]): ChangedSetting[] => {
        if (!differs(document, key, value)) return [];
        const reviewed = Number(own?.[key] ?? oldest);
        const { secret, sent_to: sentTo } = definitionOf(document, key);
        const itself = changeOf(document, key, reviewed);
        const destinations = (value === null ? [] : (sentTo ?? [])).flatMap((place) =>
          place in changes ? [] : related(document, place, reviewed),
        );
        const defaults = key === 'enabled' ? defaultsChanged(sent) : {};
        if (!itself && !destinations.length && !defaults.also_changed) return [];
        const state = stateOf(document, key);
        return [
          {
            document,
            key,
            value: (secret ? state?.configured : state?.value)!,
            revision: revisions.get(document) ?? 1,
            ...itself,
            ...(destinations.length ? { destinations } : {}),
            ...defaults,
          },
        ];
      });
    });
  /** Saves whatever the revision that was reviewed: also what another administrator does. */
  const save = (
    change: ConfigurationChange,
    by = ADA,
    // Each save at a time of its own, which the records of its documents share.
    at = new Date(Date.UTC(2026, 11, 29, 10) + saves).toISOString(),
  ): SavedConfiguration => ({
    documents: change.documents.map(({ document, host, changes }) => {
      const before = read().documents[document]?.settings ?? {};
      const now = revisions.get(document) ?? 1;
      const made = Object.entries(changes).filter(([key, value]) => differs(document, key, value));
      if (!made.length) return { document, host: host ?? null, revision: now, changes: [] };
      const revision = now + 1;
      revisions.set(document, revision);
      const changed = made.map(([key, value]) => {
        const definition = definitionOf(document, key);
        const { value: previous, configured, read_only } = before[key];
        const state = definition.secret
          ? { configured: value !== null }
          : { value: (value ?? definition.default) as SettingState['value'] };
        // Without a value of its own it has the default of the other document again.
        if (value === null && definition.default_from) delete saved[`${document}/${key}`];
        else saved[`${document}/${key}`] = { ...state, ...(read_only && { read_only }) };
        const usual = DEFAULTS_RECORDED.includes(document) ? definition.default : null;
        const values = definition.secret
          ? [configured ?? false, value !== null]
          : [previous === definition.default ? usual : previous, value ?? usual];
        const [old, given] = values.map(recorded);
        return {
          key,
          secret: definition.secret ?? false,
          ...{ previous: old.value, final: old.final, previous_cut: old.cut },
          ...{ value: given.value, value_final: given.final, value_cut: given.cut },
        };
      });
      const record = {
        document,
        host: host ?? null,
        id: (saves += 1),
        revision,
        by,
        at,
        note: change.note ?? null,
        origin: 'save',
        in_use: null,
      };
      records.set(document, [
        ...changed.map((one) => ({ ...record, ...one }) as SettingChange),
        ...(records.get(document) ?? []),
      ]);
      return { document, host: host ?? null, revision, changes: changed };
    }) as SavedConfiguration['documents'],
  });
  const recordsOf = (document?: string | null) =>
    document ? (records.get(document) ?? []) : [...records.values()].flat();
  /** The saves of `document`, or of all of them, newest first. */
  const savesIn = (document?: string | null) =>
    [...new Set(recordsOf(document).map(({ id }) => id!))].sort((a, b) => b - a);
  const savesOf = (document: string) => savesIn(document).length;
  /** What the newest `limit` saves of `document`, or of all of them, have changed. */
  const history = (document?: string | null, limit = 50): ConfigurationHistory => ({
    changes: savesIn(document)
      .slice(0, limit)
      .flatMap((id) => recordsOf(document).filter((change) => change.id === id)),
    next_before: null,
  });
  /** The values that one setting had, newest first, from before the save `before` on. */
  const historyOf = (
    { document, key }: SettingPlace,
    { before = Infinity, limit = 50 } = {},
  ): ConfigurationHistory => {
    const all = recordsOf(document).filter((one) => one.key === key);
    const left = all.filter((one) => one.id! < before);
    const { secret, default: usual } = definitionOf(document, key);
    const changes = left.slice(0, limit).map((one) => ({
      ...one,
      in_use: one === all[0] && (secret || !!one.value_cut || !differs(document, key, one.value)),
    }));
    const first = left.length <= limit ? all.at(-1) : undefined;
    // What was there before the first record, unless that was the default.
    if (first && (first.previous || !secret) && (first.previous ?? usual) !== usual)
      changes.push({
        ...first,
        ...{ id: null, by: null, at: null, note: null, revision: null, in_use: false },
        ...{ origin: 'earlier', value: first.previous, value_final: first.final },
        ...{ value_cut: first.previous_cut, previous: null, final: null, previous_cut: null },
      });
    return { changes, next_before: left.length > limit ? left[limit - 1].id : null };
  };
  /** Something has been set up, or is needed now. */
  const needs = (now: SetupState) => void (left.setup = now);
  return { read, save, savesOf, changedSince, history, historyOf, needs };
}
