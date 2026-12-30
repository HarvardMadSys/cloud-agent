// What the shared parts for changing a value know: settings, their values, and one function that
// saves. Where a value is stored is the editor's to know.

export type SettingValue = string | number | boolean | string[];

/**
 * Names one value: its stored document, its key, and the server or the lease whose own value it is,
 * if any.
 */
export interface ValueRef {
  document: string;
  host?: string;
  /** The allocation that a lease is of. It may have no server. */
  allocation?: string;
  key: string;
}

/** Reads a setting as the page shows it: what is entered, else what is saved. */
export type ValueReader = (setting: ValueRef) => SettingValue | undefined;

/**
 * One change of a review. `to: null` means the default, or on a server the value for every server.
 * A secret's value is never read, so `from` says whether it was set.
 */
export interface Change extends ValueRef {
  from: SettingValue;
  to: SettingValue | null;
  /** The revision of its document that it was made from. */
  revision: number;
  /** The same of the document that has its document's defaults, where another one has them. */
  defaults?: number;
}

/** One value that a save replaced, from the server's record of it. */
export interface Replaced {
  key: string;
  /**
   * What it was: null for the default, and on a server for the value of every server. Of a secret,
   * whether it was set.
   */
  previous: SettingValue | null;
  /** Why `previous` cannot be saved again. */
  final?: string;
  /** What the record holds of a text too long for it: its start, and its length in characters. */
  cut?: { start: string; length: number };
}

export type SavedDocument = Omit<ValueRef, 'key'> & {
  revision: number;
  /**
   * What the save changed. A setting that somebody else had set to the same is not among it.
   * Without this, everything that was sent.
   */
  replaced?: Replaced[];
};
/** Why a value was not accepted. It may name the other half of a pair that is not in the review. */
export type Refusal = ValueRef & { message: string };
/** A setting that says where a secret is sent, as somebody else changed it. */
export interface ChangedDestination {
  /** In the document of the secret. */
  key: string;
  value: SettingValue;
  /** What it was as the person saw it, where that is told. */
  previous?: SettingValue;
  by?: string;
  at?: string;
}

/** Another setting that a value was entered with, as somebody else changed it. */
export interface ChangedBeside extends ChangedDestination {
  /** The document with the defaults, or its own. */
  document: string;
}

/**
 * Somebody else changed the value since the person saw it, or where it is sent, for a secret.
 * `value: null` is a server that has no value of its own any more. `revision` is that of the
 * document with this value: nothing else that was sent was changed up to it.
 */
export type Conflict = ValueRef & {
  value: SettingValue | null;
  revision: number;
  /** Who changed the value itself, where a record says so. */
  by?: string;
  at?: string;
  destinations?: ChangedDestination[];
  /** What else was changed that the value was reviewed with, as the defaults it would store. */
  beside?: ChangedBeside[];
  /** Of the document with those defaults, the revision that has them as they are now. */
  defaults?: number;
};

export type SaveOutcome =
  /** `warning` is what is wrong all the same. There is no way back from such a save. */
  | { saved: SavedDocument[]; warning?: string }
  | { refused: Refusal[] }
  | { conflicts: Conflict[] }
  /**
   * `lost` where the answer was: `failed` then says all that is known of the save. `look` where it
   * may have been made all the same: what it saved, if the settings that the page has read by now
   * hold all of its changes.
   */
  | { failed: string; lost?: boolean; look?: () => Promise<SavedDocument[] | null> };

/**
 * Saves all of `changes` or none. It answers once the editor has the values that are saved now, its
 * own or those of a conflict.
 */
export type Save = (changes: Change[], note: string) => Promise<SaveOutcome>;

/** What a change waits for: another setting, or something that is done on a page of its own. */
export interface Needed {
  /** The `idOf` the setting to change, also where `place` says where. */
  id: string;
  /** Undefined for one that the page does not show. */
  field?: SettingField;
  /** Where it is solved, if not at the setting. */
  place?: { label: string; href: string };
  message: string;
  /** It may be solved by now, which only the server knows, so it holds no save back. */
  unsure?: boolean;
}

/** What follows from a change, said in its review. */
export interface Consequence {
  /** One short sentence. Left out where `count` writes it. */
  text?: string;
  /** Names what the editor counts before the change can be saved (`counts` of `ValueEditing`). */
  count?: string;
  /** `changed` is a value that was set becoming another one, `set` any that is not empty. */
  when: 'lowered' | 'changed' | 'set' | { to: SettingValue };
}

/** One setting, as its row, its info icon and its review need it. */
export interface SettingField extends ValueRef {
  label: string;
  /** The name it had before, which a search finds too. */
  former?: string;
  /** Its environment variable and other words that a search finds it by. */
  searchWords?: string;
  /** Where it is, from the page's section to its group: `['Tasks', 'Limits per user']`. */
  path: string[];
  kind: 'boolean' | 'choice' | 'number' | 'text' | 'longText' | 'list' | 'secret';
  default: SettingValue;
  /** Whose value the default is, where another setting has it: `new servers`. */
  defaultOf?: string;
  /**
   * What it is without a value, where that is not known here: `The number from its installation`.
   * Its default is `''` then, and so is its value while it has none.
   */
  unset?: string;
  /** The number that is used now while it has no value, where that is known. */
  usedWithout?: number;
  /**
   * What the deployment has for it, which is used while nothing is saved: the value, or of a secret
   * where it is, and a sentence that says where that is set and how to use another one.
   */
  given?: { value: string; source: string };
  description?: string;
  /** Its guide, as `page.md#section` under `docs/developer`. */
  guide?: string;
  /**
   * One that is `disabled` says in its label why it cannot be chosen, and `name` is the label
   * without that. `consequence` is what follows from choosing it.
   */
  choices?: {
    value: string;
    label: string;
    name?: string;
    disabled?: boolean;
    consequence?: string | null;
  }[];
  /** The most entries of a list whose entries are chosen. */
  most?: number;
  /** The unit a number is stored in (`lib/amounts.ts`). */
  unit?: string;
  integer?: boolean;
  /** What 0 means where it is no amount: `No limit`, `Off`, `Never`. */
  zero?: string;
  minimum?: number;
  maximum?: number;
  /** The key of the setting in the same document that it may not exceed. */
  notAbove?: string;
  /** Of a text, in characters. */
  maximumLength?: number;
  minimumBytes?: number;
  /** Of a secret, the keys of the settings that say where it is sent, in its document. */
  sentTo?: string[];
  /** The order of a list's entries means something. */
  ordered?: boolean;
  /** `New turns`, where a change does not apply at once. */
  appliesTo?: string;
  consequence?: Consequence;
  /** Why it cannot be changed here. */
  readOnly?: string;
  /** It is a value of one user, and none of the settings: its (i) has no key and no default. */
  ownOnly?: boolean;
  /** A secret this service makes up itself, so Create can. */
  creates?: boolean;
  /** What to know about a value that is allowed all the same. */
  warn?: (value: SettingValue) => string | null;
  /**
   * What to know about its change together with the other settings, as they will be. Said in the
   * review, in the place of `warn`.
   */
  warnInReview?: (valueOf: (setting: ValueRef) => SettingValue | undefined) => string | null;
  /** What servers cost follows from it: a list of what others changed never folds it away. */
  costs?: boolean;
  /** What stands under its control and warns of nothing, such as how many entries are needed. */
  note?: (value: SettingValue) => string | null;
  /** Of a switch that is off, what it needs before it can be on, as far as this page knows. */
  needs?: Needed[];
}

/** The servers that use a value, and the names of those that should and do not yet. */
export interface Rollout {
  using: number;
  notYet: string[];
}

/** A server and the value it has in place of the one for every server. */
export interface OwnValue {
  server: string;
  value: SettingValue;
}

/** What is saved for a setting now. */
export interface Saved {
  /** Whether it is set, for a secret. */
  value: SettingValue;
  /** What every server has, for a setting of one server that has a value for all of them. */
  everyServer?: SettingValue;
  /** Whether this server has a value of its own in place of `everyServer`. */
  own?: boolean;
  /** What this server still uses, until it has taken up `value`. */
  inUse?: SettingValue;
  /** It has no value of its own: `value` is the default, and changes with it. */
  followsDefault?: boolean;
  /** Why the stored value cannot be used. `value` is what is used in its place. */
  problem?: string;
  /** The servers with a value of their own, by name. */
  ownOn?: OwnValue[];
  /** How far it has reached the servers that are connected. */
  rollout?: Rollout;
}

/**
 * The same, with the revision of its document that it was read with, and that of the document which
 * has its document's defaults, where another one has them.
 */
export type SavedAt = Saved & { revision: number; defaults?: number };
