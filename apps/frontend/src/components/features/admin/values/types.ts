// What the shared parts for changing a value know: settings, their values, and one function that
// saves. Where a value is stored is the editor's to know.

export type SettingValue = string | number | boolean | string[];

/** Names one value: its stored document, its key, and the server whose own value it is, if any. */
export interface ValueRef {
  document: string;
  host?: string;
  key: string;
}

/**
 * One change of a review. `to: null` means the default, or on a server the value for every server.
 * A secret's value is never read, so `from` says whether it was set.
 */
export interface Change extends ValueRef {
  from: SettingValue;
  to: SettingValue | null;
}

export type SavedDocument = Omit<ValueRef, 'key'> & { revision: number };
/** Why a value was not accepted. It may name the other half of a pair that is not in the review. */
export type Refusal = ValueRef & { message: string };
/** Somebody else changed the value since the person saw it. */
export type Conflict = ValueRef & { value: SettingValue; by?: string; at?: string };

export type SaveOutcome =
  | { saved: SavedDocument[] }
  | { refused: Refusal[] }
  | { conflicts: Conflict[] }
  | { failed: string };

/**
 * Saves all of `changes` or none. It answers once the editor has the values that are saved now, its
 * own or those of a conflict.
 */
export type Save = (changes: Change[], note: string) => Promise<SaveOutcome>;

/** What follows from a change, said in its review. */
export interface Consequence {
  /** One short sentence. Left out where `count` writes it. */
  text?: string;
  /** Names what the editor counts before the change can be saved (`counts` of `ValueEditing`). */
  count?: string;
  /** `changed` is a value that was set becoming another one. */
  when: 'lowered' | 'changed' | { to: SettingValue };
}

/** One setting, as its row, its info icon and its review need it. */
export interface SettingField extends ValueRef {
  label: string;
  /** Where it is, from the page's section to its group: `['Tasks', 'Limits per user']`. */
  path: string[];
  kind: 'boolean' | 'choice' | 'number' | 'text' | 'longText' | 'list' | 'secret';
  default: SettingValue;
  description?: string;
  /** Its guide, as `page.md#section` under `docs/developer`. */
  guide?: string;
  choices?: { value: string; label: string }[];
  /** The unit a number is stored in (`lib/amounts.ts`). */
  unit?: string;
  integer?: boolean;
  /** What 0 means where it is no amount: `No limit`, `Off`, `Never`. */
  zero?: string;
  minimum?: number;
  maximum?: number;
  /** Of a text, in characters. */
  maximumLength?: number;
  minimumBytes?: number;
  /** The order of a list's entries means something. */
  ordered?: boolean;
  /** `New turns`, where a change does not apply at once. */
  appliesTo?: string;
  consequence?: Consequence;
  /** Why it cannot be changed here. */
  readOnly?: string;
  /** What to know about a value that is allowed all the same. */
  warn?: (value: SettingValue) => string | null;
}

/** What is saved for a setting now. */
export interface Saved {
  /** Whether it is set, for a secret. */
  value: SettingValue;
  /** What every server has, for a server that has a value of its own. */
  everyServer?: SettingValue;
}
