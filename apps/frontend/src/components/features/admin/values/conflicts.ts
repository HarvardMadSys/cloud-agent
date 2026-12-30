// What somebody else saved while a value was entered, and what the editor knows of it.
import type {
  ChangedDestination,
  Conflict,
  SavedAt,
  SettingField,
  SettingValue,
  ValueRef,
} from './types';
import { sameValue, valueWithout } from './words';

export type Question = Omit<Conflict, keyof ValueRef>;

/**
 * What is to be asked about a value that was entered over `from`: what the server `reported`, or
 * what this page has read since. Of a secret the page sees too little, so only the server asks.
 */
export function questionAt(
  field: SettingField,
  from: SettingValue,
  saved: SavedAt,
  reported: Question | undefined,
  savedOf: (field: Pick<SettingField, 'document' | 'key'>) => SavedAt | undefined,
): Question | null {
  const { value, revision, followsDefault } = saved;
  if (field.kind === 'secret') {
    if (!reported?.destinations) return reported ?? null;
    // Those that were changed again have another value now. Who did it is not known yet.
    const destinations = reported.destinations.map((one): ChangedDestination => {
      const now = savedOf({ document: field.document, key: one.key });
      const newer = now && now.revision > reported.revision && !sameValue(now.value, one.value);
      return newer ? { key: one.key, value: now.value } : one;
    });
    return { ...reported, destinations };
  }
  if (reported) {
    // Of a text that can hold a credential the server says only whether there is one.
    const untold = typeof reported.value === 'boolean' && field.kind !== 'boolean';
    const told = untold ? { ...reported, value } : reported;
    const shown = told.value ?? valueWithout(field, saved);
    if (revision <= told.revision || sameValue(value, shown)) return told;
  }
  // A new default is no value of this setting. The server says which of them a save would store.
  return followsDefault || sameValue(value, from) ? null : { value, revision };
}
