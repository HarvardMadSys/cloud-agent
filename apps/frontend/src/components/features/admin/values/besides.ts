// What a value of an editor depends on besides itself: what is entered for other settings, and the
// settings that a change needs or keeps without naming them.
import type {
  Change,
  Needed,
  Refusal,
  SavedAt,
  SettingField,
  SettingValue,
  ValueReader,
  ValueRef,
} from './types';
import { idOf, inOneDocument, isEmpty, valueNow, valueWithout } from './words';

/** Reads a field as it is while others have the values `valueOf` reads. */
export type Resolve = (field: SettingField, valueOf: ValueReader) => SettingField;

export interface Resolved {
  fieldOf: (setting: ValueRef) => SettingField | undefined;
  valueOf: ValueReader;
}

/** Every field as `resolve` has it, with the values that are entered, else those that are saved. */
export function resolvedWith(
  fields: readonly SettingField[],
  savedOf: (field: SettingField) => SavedAt,
  drafts: Record<string, { to: SettingValue | null }>,
  resolve: Resolve | undefined,
): Resolved {
  const plain = new Map(fields.map((field) => [idOf(field), field]));
  const resolved = new Map<string, SettingField>();
  const fieldOf = (setting: ValueRef) => {
    const id = idOf(setting);
    const field = resolved.get(id) ?? plain.get(id);
    if (!field || !resolve || resolved.has(id)) return field;
    // Two settings that ask for each other's values get the plain one.
    resolved.set(id, field);
    const now = resolve(field, valueOf);
    resolved.set(id, now);
    return now;
  };
  const valueOf: ValueReader = (setting) => {
    const field = fieldOf(setting);
    if (!field) return undefined;
    const saved = savedOf(field);
    const draft = drafts[idOf(field)];
    if (!draft || field.kind === 'secret') return valueNow(field, saved);
    return draft.to ?? valueWithout(field, saved);
  };
  return { fieldOf, valueOf };
}

/** The settings of the document of `keeper` that have no value, and the default that each keeps. */
export function keptWith(
  keeper: Change,
  fields: readonly SettingField[],
  changes: Change[],
  savedOf: (field: SettingField) => SavedAt,
) {
  const changed = new Set(changes.map(idOf));
  return fields
    .filter(
      (field) =>
        inOneDocument(field, keeper) &&
        !changed.has(idOf(field)) &&
        savedOf(field).followsDefault === true &&
        // An empty text is not stored. An empty list is, and says that any will do.
        (field.kind === 'list' || !isEmpty(field.default)),
    )
    .map((field) => ({ field, value: field.default }));
}

interface Reviewed {
  id: string;
  field: SettingField;
  change: Change;
}

/** `needs` with one that the server has named, in the place of what this page knew of it. */
export function neededWith(needs: Needed[], named: Needed): Needed[] {
  const known = needs.find(({ id }) => id === named.id);
  if (!known) return [...needs, named];
  return needs.map((one) => (one === known ? { ...named, place: known.place } : one));
}

/** The change that a refusal of `named`, which is not in the review, is about. */
export function changeAbout<One extends Reviewed>(
  named: Refusal,
  reviewed: One[],
  about: SettingField | undefined,
  /** The change that keeps defaults: it needs every one of them. */
  keeper: Change | undefined,
): One | undefined {
  const near = reviewed.filter(({ change }) => inOneDocument(change, named));
  const keeping = keeper && reviewed.find(({ id }) => id === idOf(keeper));
  return (
    // A saved secret is refused because of where it would be sent now.
    near.find(({ change }) => about?.sentTo?.includes(change.key)) ??
    keeping ??
    near.find(({ field }) => field.path.join('/') === about?.path.join('/')) ??
    near[0] ??
    reviewed[0]
  );
}
