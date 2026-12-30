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
import { idOf } from '@/components/features/admin/values/words';
import {
  CONFIGURATION_CHANGED,
  SAVED_NOT_LOADED,
  SETTINGS_REFUSED,
  type ChangedSetting,
  type Configuration,
  type ConfigurationChange,
  type RefusedSetting,
  type SavedConfiguration,
  type SettingDefinition,
} from '@/lib/api/adminConfiguration';
import { APIError, getErrorMessage } from '@/lib/utils/errors';

import { valueFrom, valueToSend } from './catalogue';

export interface ConfigurationStore {
  /** The settings on screen, or those saved now where none are. */
  current: () => Promise<Configuration>;
  /** Reads them again for the page too. */
  readAgain: () => Promise<Configuration>;
  send: (change: ConfigurationChange) => Promise<SavedConfiguration>;
}

type Definitions = ReadonlyMap<string, SettingDefinition>;
type Document = ConfigurationChange['documents'][number] & { reviewed: Record<string, number> };

const definitionsIn = ({ pages }: Configuration): Definitions =>
  new Map(
    pages.flatMap(({ groups }) =>
      groups.flatMap(({ settings }) => settings.map((one) => [idOf(one), one] as const)),
    ),
  );

const placeOf = ({
  document,
  host,
  key,
}: Pick<RefusedSetting, 'document' | 'host' | 'key'>): ValueRef => ({
  document,
  ...(host ? { host } : {}),
  key,
});

/**
 * Each change goes with the revision that it was made from, from which the server tells whether
 * somebody has changed the setting since, or where a secret is sent.
 */
function requestFor(changes: Change[], note: string) {
  const documents = new Map<string, Document>();
  for (const { document, host, key, to, revision } of changes) {
    const place = idOf({ document, host, key: '' });
    const found = documents.get(place) ?? {
      document: document as Document['document'],
      ...(host ? { host } : {}),
      reviewed_revision: revision,
      reviewed: {},
      changes: {},
    };
    found.reviewed_revision = Math.min(found.reviewed_revision, revision);
    found.reviewed[key] = revision;
    found.changes[key] = valueToSend(to);
    documents.set(place, found);
  }
  return { ...(note ? { note } : {}), documents: [...documents.values()] };
}

/** `value` of `ref`, as its control takes it. */
const valueIn = (definitions: Definitions, { document, key }: ValueRef, value: unknown) => {
  const definition = definitions.get(idOf({ document, key }));
  return definition ? valueFrom(definition, value) : (value as SettingValue);
};

function conflictOf(changed: ChangedSetting, definitions: Definitions): Conflict {
  const { document, value, revision, by, at, destinations } = changed;
  const place = placeOf(changed);
  return {
    ...place,
    value: valueIn(definitions, place, value),
    revision,
    by: by ?? undefined,
    at: at ?? undefined,
    destinations: destinations?.map(({ key, value: now, ...who }) => ({
      key,
      value: valueIn(definitions, { document, key }, now),
      ...who,
    })),
  };
}

function savedDocumentOf(
  { document, host, revision, changes }: SavedConfiguration['documents'][number],
  definitions: Definitions,
): SavedDocument {
  return {
    document,
    ...(host ? { host } : {}),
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
          (one): Refusal => ({ ...placeOf(one), message: one.message }),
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

/** Saves reviewed changes of any documents, all of them or none. */
export function configurationSave({ current, readAgain, send }: ConfigurationStore): Save {
  return async (changes, note) => {
    let definitions: Definitions = new Map();
    let documents: SavedConfiguration['documents'];
    try {
      definitions = definitionsIn(await current());
      ({ documents } = await send(requestFor(changes, note)));
    } catch (cause) {
      if (cause instanceof APIError && cause.code === SAVED_NOT_LOADED) {
        await readAgain().catch(() => undefined);
        return { saved: [], warning: cause.message };
      }
      const outcome = refusalOf(cause, definitions);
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
