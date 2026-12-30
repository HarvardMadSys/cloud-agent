import type {
  ChangedSetting,
  Configuration,
  ConfigurationChange,
  ConfigurationHistory,
  SavedConfiguration,
  SettingChange,
  SettingsPageView,
  SettingState,
} from '@/lib/api/adminConfiguration';

import serverSettings from './serverSettings.json';
import pages from './settingsPages.json';

/** What the control plane publishes. A test of the control plane keeps the file as it is. */
export const SETTINGS_PAGES = pages as unknown as SettingsPageView[];

/** What it publishes for the page of one server: its own settings, and those of its lease. */
export const SERVER_SETTINGS = serverSettings as unknown as Pick<Configuration, 'server' | 'lease'>;

type States = Record<string, Partial<SettingState>>;
type Saving = ConfigurationChange['documents'][number];

const DEFINITIONS = SETTINGS_PAGES.flatMap(({ groups }) =>
  groups.flatMap(({ settings }) => settings),
);

/** `document/key` of every setting. */
export const SETTING_IDS = DEFINITIONS.map(({ document, key }) => `${document}/${key}`);

/** Everything at its default but `states`, which are named `document/key`. */
export function configurationOf(
  states: States = {},
  documents: Record<string, object> = {},
): Configuration {
  const found: Record<string, { revision: number; settings: Record<string, SettingState> }> = {};
  for (const definition of DEFINITIONS) {
    const { document, key, secret, default_from: from } = definition;
    found[document] ??= { revision: 1, settings: {}, ...documents[document] };
    // One that has the default of another document says so while it has no value of its own.
    const followed = from && states[`${from}/${key}`]?.value;
    found[document].settings[key] = {
      ...(secret ? { configured: false } : { value: followed ?? definition.default }),
      ...(from && !(`${document}/${key}` in states) ? { follows_default: true } : {}),
      ...states[`${document}/${key}`],
    };
  }
  return { pages: SETTINGS_PAGES, ...SERVER_SETTINGS, documents: found } as Configuration;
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

/** How much of a text the record holds. */
const RECORDED = 4096;
/** The value from before a change as the record has it: of a long text, the start alone. */
function recordedBefore(previous: unknown) {
  if (typeof previous !== 'string' || previous.length <= RECORDED) return { previous };
  const [start, length] = [previous.slice(0, RECORDED), previous.length];
  return {
    previous: `${start}…`,
    final: 'Only the start of this text was recorded.',
    previous_cut: { start, length },
  };
}

/** Reads and saves as the control plane does, one revision for every document. */
export function settingsServer(states: States = {}, documents: Record<string, object> = {}) {
  const saved = structuredClone(states);
  /** Of each document, newest first. */
  const records = new Map<string, SettingChange[]>();
  const revisions = new Map<string, number>();
  let saves = 0;
  const read = () =>
    configurationOf(
      saved,
      Object.fromEntries(
        DEFINITIONS.map(({ document }) => [
          document,
          { ...documents[document], revision: revisions.get(document) ?? 1 },
        ]),
      ),
    );
  const definitionOf = (document: string, key: string) =>
    DEFINITIONS.find((one) => one.document === document && one.key === key)!;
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
  /** The changed defaults of new servers that auto-scaling would store, being turned on. */
  const defaultsChanged = ({ document, changes, defaults_revision: after }: Saving) => {
    if (document !== 'autoscaling' || changes.enabled !== true) return {};
    const own = (key: string) => `${document}/${key}` in saved || key in changes;
    const also = DEFINITIONS.filter((one) => one.default_from && !own(one.key)).flatMap(
      ({ key, default_from: from }) => {
        const changed = changeOf(from!, key, after ?? 0);
        return changed
          ? [{ document: from!, key, value: stateOf(from!, key)!.value!, ...changed }]
          : [];
      },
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
        const destinations = (value === null ? [] : (sentTo ?? [])).flatMap((place) => {
          const moved = place in changes ? undefined : changeOf(document, place, reviewed);
          const { value: now } = stateOf(document, place) ?? {};
          return moved ? [{ document, key: place, value: now!, ...moved }] : [];
        });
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
  const save = (change: ConfigurationChange, by = ADA): SavedConfiguration => ({
    documents: change.documents.map(({ document, host, changes }) => {
      const before = read().documents[document]?.settings ?? {};
      const now = revisions.get(document) ?? 1;
      const made = Object.entries(changes).filter(([key, value]) => differs(document, key, value));
      if (!made.length) return { document, host: host ?? null, revision: now, changes: [] };
      const revision = now + 1;
      revisions.set(document, revision);
      const recorded = made.map(([key, value]) => {
        const definition = definitionOf(document, key);
        const { value: previous, configured } = before[key];
        saved[`${document}/${key}`] = definition.secret
          ? { configured: value !== null }
          : { value: (value ?? definition.default) as SettingState['value'] };
        return {
          key,
          secret: definition.secret ?? false,
          final: null,
          previous_cut: null,
          ...recordedBefore((definition.secret ? configured : previous) ?? null),
          value: definition.secret ? value !== null : value,
        };
      });
      const record = {
        document,
        host: host ?? null,
        id: (saves += 1),
        revision,
        by,
        at: '2026-12-29T10:00:00Z',
        note: change.note ?? null,
        value_final: null,
        value_cut: null,
        origin: 'save',
        in_use: null,
      };
      records.set(document, [
        ...recorded.map((one) => ({ ...record, ...one }) as SettingChange),
        ...(records.get(document) ?? []),
      ]);
      return { document, host: host ?? null, revision, changes: recorded };
    }) as SavedConfiguration['documents'],
  });
  const recorded = (document?: string | null) =>
    document ? (records.get(document) ?? []) : [...records.values()].flat();
  /** The saves of `document`, or of all of them, newest first. */
  const savesIn = (document?: string | null) =>
    [...new Set(recorded(document).map(({ id }) => id!))].sort((a, b) => b - a);
  const savesOf = (document: string) => savesIn(document).length;
  /** What the newest `limit` saves of `document`, or of all of them, have changed. */
  const history = (document?: string | null, limit = 50): ConfigurationHistory => ({
    changes: savesIn(document)
      .slice(0, limit)
      .flatMap((id) => recorded(document).filter((change) => change.id === id)),
    next_before: null,
  });
  return { read, save, savesOf, changedSince, history };
}
