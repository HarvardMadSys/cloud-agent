import type {
  Change,
  Conflict,
  Refusal,
  Replaced,
  Save,
  SavedDocument,
  SaveOutcome,
  SettingValue,
  ValueRef,
} from '@/components/features/admin/values/types';
import { ANSWER_LOST, idOf, refOf, sameValue } from '@/components/features/admin/values/words';
import {
  CONFIGURATION_CHANGED,
  SAVED_NOT_LOADED,
  SETTINGS_REFUSED,
  type ChangedSetting,
  type Configuration,
  type ConfigurationChange,
  type RefusedSetting,
  type SavedConfiguration,
  type SettingChange,
  type SettingDefinition,
} from '@/lib/api/adminConfiguration';
import { isUnanswered } from '@/lib/api/serverReach';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { valueFrom, valueToSend } from './catalogue';

export interface ConfigurationStore {
  /** The settings on screen, or those saved now where none are. */
  current: () => Promise<Configuration>;
  /** Reads again, for the page too, what it shows of them. */
  readAgain: () => Promise<Configuration>;
  send: (change: ConfigurationChange) => Promise<SavedConfiguration>;
  /** The newest changes of `document`, and whether this administrator made each. Setup has none. */
  recorded?: (document: string) => Promise<(SettingChange & { mine: boolean })[]>;
}

type Definitions = ReadonlyMap<string, SettingDefinition>;
/** The revision now of the document that has the defaults of another one, by that other one. */
type DefaultsNow = ReadonlyMap<string, number>;
type Document = ConfigurationChange['documents'][number] & { reviewed: Record<string, number> };

/** Of every setting, by the id it has without a server: a server's own value is of `servers`. */
function definitionsIn({ pages, server = [], lease = [] }: Configuration): Definitions {
  const groups = [...pages.flatMap((page) => page.groups), ...server, ...lease];
  const known = groups.flatMap(({ settings }) => settings);
  const own = known.filter(({ document }) => document === 'servers');
  return new Map([
    ...known.map((one) => [idOf(one), one] as const),
    ...own.map((one) => [idOf({ document: 'server', key: one.key }), one] as const),
  ]);
}

function defaultsNow({ documents }: Configuration, definitions: Definitions): DefaultsNow {
  const found = new Map<string, number>();
  for (const { document, default_from: from } of definitions.values()) {
    if (from) found.set(document, documents[from]?.revision ?? 0);
  }
  return found;
}

/** A lease is named by its allocation alone, since its server may be changing. */
const placeOf = ({
  document,
  host,
  allocation_id: allocation,
}: Pick<RefusedSetting, 'document' | 'host' | 'allocation_id'>) => ({
  document,
  ...(allocation ? { allocation } : host ? { host } : {}),
});

/**
 * Each change goes with the revision that it was made from, from which the server tells whether
 * somebody has changed the setting since, or where a secret is sent. The same is said of the
 * defaults that a document may store: `defaults` has their revision for a change without one.
 */
function requestFor(changes: Change[], note: string, defaults: DefaultsNow) {
  const documents = new Map<string, Document>();
  for (const change of changes) {
    const { document, host, allocation, key, to, revision } = change;
    const place = idOf({ ...refOf(change), key: '' });
    const found = documents.get(place) ?? {
      document: document as Document['document'],
      ...(host ? { host } : {}),
      ...(allocation ? { allocation_id: allocation } : {}),
      reviewed_revision: revision,
      reviewed: {},
      changes: {},
    };
    found.reviewed_revision = Math.min(found.reviewed_revision, revision);
    found.reviewed[key] = revision;
    found.changes[key] = valueToSend(to);
    const reviewed = change.defaults ?? defaults.get(document);
    if (reviewed !== undefined) {
      found.defaults_revision = Math.min(found.defaults_revision ?? reviewed, reviewed);
    }
    documents.set(place, found);
  }
  return { ...(note ? { note } : {}), documents: [...documents.values()] };
}

/** `value` of `ref`, as its control takes it. */
const valueIn = (definitions: Definitions, { document, key }: ValueRef, value: unknown) => {
  const definition = definitions.get(idOf({ document, key }));
  return definition ? valueFrom(definition, value) : (value as SettingValue);
};

type Related = NonNullable<ChangedSetting['also_changed']>[number];

function conflictOf(changed: ChangedSetting, definitions: Definitions): Conflict {
  const { document, key: named, value, revision, by, at, destinations } = changed;
  const { also_changed: besides, defaults_revision: defaults } = changed;
  /** `previous` is null where it is not known, and left out by a control plane from before it. */
  const related = (one: Related) => ({
    key: one.key,
    value: valueIn(definitions, one, one.value),
    previous: one.previous == null ? undefined : valueIn(definitions, one, one.previous),
    by: one.by,
    at: one.at,
  });
  return {
    ...placeOf(changed),
    key: named,
    // Null on one server is no value of its own, which its default must not hide.
    value:
      value === null && document === 'server'
        ? null
        : valueIn(definitions, { document, key: named }, value),
    revision,
    by: by ?? undefined,
    at: at ?? undefined,
    destinations: destinations?.map(related),
    beside: besides?.map((one) => ({ document: one.document, ...related(one) })),
    defaults: defaults ?? undefined,
  };
}

function savedDocumentOf(
  saved: SavedConfiguration['documents'][number],
  definitions: Definitions,
): SavedDocument {
  const { document, revision, changes } = saved;
  return {
    ...placeOf(saved),
    revision,
    // A control plane from before this page says nothing of it, so nothing can be taken back.
    replaced: (changes ?? []).map(
      ({ key, previous, final, previous_cut: cut }): Replaced => ({
        key,
        previous: previous === null ? null : valueIn(definitions, { document, key }, previous),
        final: final ?? undefined,
        cut: cut ?? undefined,
      }),
    ),
  };
}

/** The control plane is from before this page, as while an update is under way. */
const UPDATING =
  'Nothing was saved, because the server is being updated. Save again when the update is finished.';

function refusalOf(cause: unknown, definitions: Definitions): SaveOutcome {
  const settings = cause instanceof APIError ? cause.details?.settings : undefined;
  if (cause instanceof APIError && Array.isArray(settings) && settings.length) {
    if (cause.code === SETTINGS_REFUSED) {
      return {
        refused: (settings as RefusedSetting[]).map(
          (one): Refusal => ({ ...placeOf(one), key: one.key, message: one.message }),
        ),
      };
    }
    if (cause.code === CONFIGURATION_CHANGED) {
      const changed = settings as ChangedSetting[];
      // Without it the answer to a question could not be saved.
      if (changed.some(({ revision }) => typeof revision !== 'number')) return { failed: UPDATING };
      return { conflicts: changed.map((one) => conflictOf(one, definitions)) };
    }
  }
  return { failed: getErrorMessage(cause) };
}

/** Whether the save may have been made: the server failed at it, or `isAnswerLost`. */
const isLost = (cause: unknown) =>
  cause instanceof APIError
    ? (cause.statusCode ?? 500) >= 500
    : cause instanceof TypeError || cause instanceof SyntaxError;

/** Whether no answer of the server came, but none, a part of one, or that of a proxy. */
const isAnswerLost = (cause: unknown) => isUnanswered(cause) || !(cause instanceof APIError);

/** What is known of changes whose answer was lost. `now` is null where nothing could be read. */
function lostInWords(changes: Change[], now: Configuration | null) {
  if (!now) {
    return 'The answer was lost, and the settings cannot be read. The changes may have been saved.';
  }
  const definitions = definitionsIn(now);
  // `now` does not have the values of one server or its lease.
  const known = changes.filter(({ document }) => document in now.documents);
  return known.every((change) => isIn(now, definitions, change))
    ? ANSWER_LOST
    : 'The answer was lost. The settings do not have all of these changes now.';
}

/** Whether `now` has `change`. Of a secret it says only whether there is one. */
function isIn(now: Configuration, definitions: Definitions, { document, key, to }: Change) {
  const definition = definitions.get(idOf({ document, key }));
  const state = now.documents[document as keyof Configuration['documents']]?.settings[key];
  if (!definition || !state || state.problem) return false;
  if (definition.secret) return Boolean(state.configured) === (to !== null);
  const wanted = to ?? valueFrom(definition, definition.default);
  return sameValue(valueFrom(definition, state.value), wanted);
}

/**
 * The documents of a save whose answer was lost, if it was made. The values alone do not tell:
 * somebody else may have saved the same ones. The record has to name this administrator, after
 * `before`, for the last change of each of them, and a save is one entry in it.
 */
async function madeOf(
  changes: Change[],
  before: Configuration,
  now: Configuration,
  recorded: ConfigurationStore['recorded'],
): Promise<SavedDocument[] | null> {
  const definitions = definitionsIn(now);
  if (!recorded || !changes.every((change) => isIn(now, definitions, change))) return null;
  const revisionOf = ({ documents }: Configuration, document: string) =>
    documents[document as keyof Configuration['documents']]?.revision ?? 0;
  const made: SavedDocument[] = [];
  for (const document of new Set(changes.map((change) => change.document))) {
    const since = revisionOf(before, document);
    const newest = await recorded(document);
    const last = changes
      .filter((change) => change.document === document)
      .map(({ key }) => newest.find((one) => one.key === key));
    const isMine = last.every(
      (one) => one?.mine && Number(one.revision) > since && one.id === last[0]?.id,
    );
    if (!isMine) return null;
    made.push({ document, revision: revisionOf(now, document) });
  }
  return made;
}

/** Saves reviewed changes of any documents, all of them or none. */
export function configurationSave(store: ConfigurationStore): Save {
  const { current, readAgain, send, recorded } = store;
  return async (changes, note) => {
    let before: Configuration | null = null;
    let definitions: Definitions = new Map();
    let documents: SavedConfiguration['documents'];
    try {
      before = await current();
      definitions = definitionsIn(before);
      ({ documents } = await send(requestFor(changes, note, defaultsNow(before, definitions))));
    } catch (cause) {
      if (cause instanceof APIError && cause.code === SAVED_NOT_LOADED) {
        await readAgain().catch(() => undefined);
        return { saved: [], warning: cause.message };
      }
      const outcome = refusalOf(cause, definitions);
      if ('failed' in outcome && before && isLost(cause)) {
        const from = before;
        const look = (now: Configuration) => madeOf(changes, from, now, recorded);
        const now = await readAgain().catch(() => null);
        const made = now && (await look(now).catch(() => null));
        if (made) return { saved: made };
        const lost = isAnswerLost(cause);
        const failed = lost ? lostInWords(changes, now) : outcome.failed;
        return { failed, lost, look: async () => look(await current()) };
      }
      if ('conflicts' in outcome) {
        try {
          // The page shows what somebody else saved before it asks about it.
          await readAgain();
        } catch (unread) {
          return { failed: getErrorMessage(unread) };
        }
      }
      return outcome;
    }
    // It is saved whatever this read says; the page tells of one that fails.
    await readAgain().catch(() => undefined);
    return { saved: documents.map((one) => savedDocumentOf(one, definitions)) };
  };
}
