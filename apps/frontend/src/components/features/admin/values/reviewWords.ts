import { useMemo } from 'react';

import { countOf, useGivenReviewWords } from './valueWords';
import { agoInWords } from './words';

/** What became of a setting: its value, or what was done with one that is not told. */
export type Became = { now: string; before?: string } | { did: 'set' | 'removed' | 'changed' };

/** Said only of settings: of a secret, and of a change whose author is known. */
export interface ReviewSettingWords {
  newValue: string;
  removed: string;
  removedWarning: string;
  /** Where a secret is sent. */
  goesWith: (places: string) => string;
  /** Somebody else changed the value too: who, when, and what to. */
  changedBy: (name: string, value: string, at?: string) => string;
  /** The same of a secret, whose value is never shown. */
  secretChanged: (did: 'set' | 'removed', name?: string, at?: string) => string;
  keepOf: (name: string) => string;
  /** They changed where a secret is sent. */
  destination: (label: string, became: Became, name?: string, at?: string) => string;
  sentThere: (label: string) => string;
  sendItThere: string;
  discardMine: (label: string) => string;
  whereSentChanged: (label: string) => string;
  /** The server says that something was changed, and not what. */
  untold: string;
  untoldOf: (label: string) => string;
  /** Over the defaults that a change stores with it. */
  keeps: (whose: string | undefined) => string;
  /** They changed another setting that the value was reviewed with. */
  besideOf: (label: string) => string;
  /** Over several of them, how many one person changed, then each, and what shows the rest. */
  changedThese: (count: number, name?: string, at?: string) => string;
  oneOfThese: (label: string, became: Became) => string;
  moreOfThese: (count: number) => string;
  saveWithThese: string;
}

/** What the review of changed values says by itself. English comes with the review. */
export interface ReviewWords {
  title: (count: number) => string;
  /** Read out before the two values. */
  from: string;
  to: string;
  showAll: string;
  showLess: string;
  appliesTo: (what: string) => string;
  leaveOut: (label: string) => string;
  note: string;
  notePlaceholder: string;
  save: string;
  saving: string;
  /** The value for all of them, inside a sentence. */
  sharedValue: string;
  changedOf: (label: string) => string;
  changed: (value: string) => string;
  keepMine: string;
  keepTheirs: string;
  settings: ReviewSettingWords;
}

const firstName = (name: string) => name.trim().split(/\s+/)[0];

/** `SMTP password` and `secret access key`, inside a sentence. */
const inSentence = (label: string) =>
  /^[A-Z][a-z]+\b/.test(label) ? label.charAt(0).toLowerCase() + label.slice(1) : label;

/** `is now on`, or `went from 16 hours to 2 days` where what it was is told. */
function becameInWords(became: Became): string {
  if ('did' in became) return `was ${became.did}`;
  const { now, before } = became;
  return before === undefined ? `is now ${now}` : `went from ${before} to ${now}`;
}

const when = (at: string | undefined) => (at ? `, ${agoInWords(at)}` : '');

export const ENGLISH_REVIEW_WORDS: ReviewWords = {
  title: (count) => `Review ${countOf(count, 'change')}`,
  from: 'From',
  to: 'to',
  showAll: 'Show all',
  showLess: 'Show less',
  appliesTo: (what) => `Applies to ${what}`,
  leaveOut: (label) => `Leave out ${label}`,
  note: 'Note (optional)',
  notePlaceholder: 'Why',
  save: 'Save',
  saving: 'Saving',
  sharedValue: 'the value for every server',
  changedOf: (label) => `${label} was changed meanwhile`,
  changed: (value) => `This was changed to ${value} meanwhile.`,
  keepMine: 'Keep mine',
  keepTheirs: 'Keep theirs',
  settings: {
    newValue: 'New value',
    removed: 'Removed',
    removedWarning: 'Features that use it may stop working until a new one is saved.',
    goesWith: (places) => `Goes with ${places}`,
    // `Ben Holt changed this to 7, 2 minutes ago.`
    changedBy: (name, value, at) => `${name} changed this to ${value}${when(at)}.`,
    secretChanged: (did, name, at) =>
      name ? `${name} ${did} this${when(at)}.` : `This was ${did} meanwhile.`,
    keepOf: (name) => `Keep ${firstName(name)}’s`,
    // `SMTP host is now mail.example.org, changed by Ben Holt, 2 minutes ago.`
    destination: (label, became, name, at) => {
      const by = 'did' in became ? ' by' : ', changed by';
      const who = name ? `${by} ${name}${when(at)}` : '';
      return `${label} ${becameInWords(became)}${who}.`;
    },
    sentThere: (label) => `Your new ${inSentence(label)} would be sent there.`,
    sendItThere: 'Send it there',
    discardMine: (label) => `Discard my ${inSentence(label)}`,
    whereSentChanged: (label) => `Where ${label} is sent was changed meanwhile`,
    untold: 'Somebody changed settings meanwhile, and it is not known which.',
    untoldOf: (label) => `${label}: settings were changed meanwhile`,
    keeps: (whose) => `Takes ${whose ? `the values of ${whose}` : 'the defaults of now'}`,
    besideOf: (label) => `${label}: values it was reviewed with were changed meanwhile`,
    // `Ben Holt changed 2 settings, 5 minutes ago`
    changedThese: (count, name, at) => {
      const settings = countOf(count, 'setting');
      if (name) return `${name} changed ${settings}${when(at)}`;
      return `${settings} ${count === 1 ? 'was' : 'were'} changed meanwhile`;
    },
    oneOfThese: (label, became) => `${label} ${becameInWords(became)}`,
    moreOfThese: (count) => `Show ${count} more`,
    saveWithThese: 'Save with these',
  },
};

export function useReviewWords(): ReviewWords {
  const given = useGivenReviewWords();
  return useMemo(() => ({ ...ENGLISH_REVIEW_WORDS, ...given }), [given]);
}
