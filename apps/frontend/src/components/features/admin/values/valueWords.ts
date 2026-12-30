import { createContext, createElement, useContext, useMemo, type ReactNode } from 'react';

import type { ReviewWords } from './reviewWords';

/** `1 setting`, `3 changes`. */
export const countOf = (count: number, one: string) => `${count} ${one}${count === 1 ? '' : 's'}`;

/** Said only of settings: of switches, lists and secrets, of a setting's key and its history. */
export interface SettingWords {
  on: string;
  off: string;
  /** Under a name: something does not work until it is set. */
  notSetUp: string;
  /** The empty field of a list that has entries. */
  addEntry: string;
  /** After where a setting stands, for one that a search found by its former name. */
  formerly: (name: string) => string;
  key: string;
  default: string;
  /** Under a name, while the value is the default that another setting has. */
  followsDefault: (whose: string) => string;
  /** Such a default behind the (i). */
  defaultOf: (value: string, whose: string) => string;
  changed: string;
  /** What a server still uses in place of the value. */
  inUseNow: string;
  ownValueOn: string;
  inUseOn: string;
  useDefault: string;
  history: string;
  copyLink: string;
  copied: string;
  set: string;
  newValue: string;
  add: string;
  addOf: (label: string) => string;
  replace: string;
  replaceOf: (label: string) => string;
  /** At an address that a saved secret goes to. */
  enterAgain: (label: string) => string;
  create: string;
  createOf: (label: string) => string;
  remove: string;
}

/**
 * What the parts for changing values say by themselves, but for the review. The console is in
 * English, so these are, and a page in the administrator's language gives its own. The unit of an
 * amount is in English in every language (`lib/amounts.ts`).
 */
export interface ValueWords {
  /** The language of the dialogs, which stand outside the page's root, if not the reader's. */
  lang?: string;
  list: (names: string[]) => string;

  notSet: string;
  /** `Default 3`, for a value that is another one. */
  defaultIs: (value: string) => string;
  was: (value: string) => string;
  /** Of the button by the open field of a secret, and in the review. */
  cancel: string;
  undo: string;
  undoOf: (label: string) => string;
  /** Under the first lines of a long text, and under all of it. */
  showAll: string;
  showLess: string;

  /** The value for all, of which a page shows one: a server, or a user. */
  shared: {
    /** Its name. */
    label: string;
    /** After a value that this one has because all of them have it. */
    after: string;
    /** Under a name, while this one has no value of its own. */
    followed: string | null;
    /** Under a name, while it has. */
    is: (value: string) => string;
    /** The two ways back to it, in that line and behind the (i). */
    useHereToo: string;
    use: string;
    /** Makes it this one's own value: in that line, where it is none at all, and behind the (i). */
    keep: string;
    keepHere: string;
  };

  allowed: string;
  appliesTo: string;
  range: (lowest: string, highest: string) => string;
  atLeast: (lowest: string) => string;
  atMost: (highest: string) => string;
  bytes: (count: string) => string;
  characters: (count: string) => string;
  /** The same as refusals. */
  between: (lowest: string, highest: string) => string;
  sentence: (words: string) => string;
  enterNumber: string;
  enterWholeNumber: string;

  /** The name of the bar, how much is in it, and that nothing is. */
  unsavedChanges: string;
  unsaved: (count: number) => string;
  noneUnsaved: string;
  notSaved: (names: string, why: string) => string;
  discard: string;
  discardOf: (names: string) => string;
  discarded: (count: number) => string;
  review: string;
  closeReview: string;
  notAllowed: (label: string) => string;

  leaveTitle: string;
  leaveText: (count: number, names: string) => string;
  leave: string;
  stay: string;

  /** Why a change is not saved with the others. */
  isNow: (label: string, value: string) => string;
  noLongerApplies: string;

  saved: (count: number) => string;
  /** After a save, with what `saved` says of it. */
  cannotGoBack: (saved: string, names: string) => string;
  undoLeavesOut: (saved: string, names: string) => string;
  changedBack: string;
  notChangedBack: (why: string) => string;
  /** Of an Undo whose answer was lost, with what is known of it. */
  undoLost: (why: string) => string;
  changedAgain: (names: string) => string;

  settings: SettingWords;
}

export const ENGLISH_VALUE_WORDS: ValueWords = {
  lang: 'en',
  list: (names) => names.join(', '),

  notSet: 'Not set',
  defaultIs: (value) => `Default ${value}`,
  was: (value) => `Was ${value}`,
  cancel: 'Cancel',
  undo: 'Undo',
  undoOf: (label) => `Undo ${label}`,
  showAll: 'Show all',
  showLess: 'Show less',

  shared: {
    label: 'Every server',
    after: ', as every server',
    // The section that it is in says so.
    followed: null,
    is: (value) => `Every server: ${value}`,
    useHereToo: 'Use here too',
    use: 'Use the value for every server',
    keep: 'Keep here',
    keepHere: 'Keep this value here',
  },

  allowed: 'Allowed',
  appliesTo: 'Applies to',
  range: (lowest, highest) => `${lowest} to ${highest}`,
  atLeast: (lowest) => `At least ${lowest}`,
  atMost: (highest) => `At most ${highest}`,
  bytes: (count) => `${count} bytes`,
  characters: (count) => `${count} characters`,
  between: (lowest, highest) => `Between ${lowest} and ${highest}.`,
  sentence: (words) => `${words}.`,
  enterNumber: 'Enter a number.',
  enterWholeNumber: 'Enter a whole number.',

  unsavedChanges: 'Unsaved changes',
  unsaved: (count) => countOf(count, 'unsaved change'),
  noneUnsaved: 'No unsaved changes',
  notSaved: (names, why) => `${names} will not be saved. ${why}`,
  discard: 'Discard',
  discardOf: (names) => `Discard ${names}`,
  discarded: (count) => `${countOf(count, 'change')} discarded`,
  review: 'Review',
  closeReview: 'Close review',
  notAllowed: (label) => `${label} has a value that is not allowed`,

  leaveTitle: 'Leave without saving?',
  leaveText: (count, names) =>
    `${countOf(count, 'change')} ${count === 1 ? 'is' : 'are'} not saved: ${names}.`,
  leave: 'Leave',
  stay: 'Stay',

  isNow: (label, value) => `${label} is now ${value}.`,
  noLongerApplies: 'It does not apply any more.',

  saved: (count) => `${countOf(count, 'setting')} saved`,
  cannotGoBack: (saved, names) => `${saved}. ${names} cannot be changed back.`,
  undoLeavesOut: (saved, names) => `${saved}. Undo leaves out ${names}.`,
  changedBack: 'Changed back',
  notChangedBack: (why) => `Not changed back. ${why}`,
  undoLost: (why) => `Undo: ${why}`,
  changedAgain: (names) => `${names} changed again since.`,

  settings: {
    on: 'On',
    off: 'Off',
    notSetUp: 'Not set up',
    addEntry: 'Add',
    formerly: (name) => ` · was ${name}`,
    key: 'Key',
    default: 'Default',
    followsDefault: (whose) => `Default of ${whose}`,
    defaultOf: (value, whose) => `${value}, as ${whose}`,
    changed: 'Changed',
    inUseNow: 'In use now',
    ownValueOn: 'Own value on',
    inUseOn: 'In use on',
    useDefault: 'Use default',
    history: 'History',
    copyLink: 'Copy link',
    copied: 'Copied',
    set: 'Set',
    newValue: 'New value',
    add: 'Add',
    addOf: (label) => `Add ${label}`,
    replace: 'Replace',
    replaceOf: (label) => `Replace ${label}`,
    enterAgain: (label) => `Enter ${label} again`,
    create: 'Create',
    createOf: (label) => `Create ${label}`,
    remove: 'Remove',
  },
};

interface Given {
  words: ValueWords;
  review: Partial<ReviewWords>;
}
const Words = createContext<Given | null>(null);

/**
 * Around the editor of a page in another language than English: around the component that calls
 * `useValueEditor`, which has messages of its own. What is said only of settings stays in English
 * where a page without them leaves it out.
 */
export function ValueWordsProvider({
  words,
  review,
  children,
}: {
  /** The same objects while the language is the same. */
  words: Omit<ValueWords, 'settings'> & Partial<Pick<ValueWords, 'settings'>>;
  review: Omit<ReviewWords, 'settings'> & Partial<Pick<ReviewWords, 'settings'>>;
  children: ReactNode;
}) {
  const value = useMemo(
    () => ({ words: { settings: ENGLISH_VALUE_WORDS.settings, ...words }, review }),
    [words, review],
  );
  return createElement(Words.Provider, { value }, children);
}

export const useValueWords = () => useContext(Words)?.words ?? ENGLISH_VALUE_WORDS;

/** What the page gave for the review, whose own English comes with it. */
export const useGivenReviewWords = () => useContext(Words)?.review;
