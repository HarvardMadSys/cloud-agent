'use client';

import { accountSetting } from '@/lib/storedSetting';
import type { NimboPlayed } from './play';

/*
 * Nimbo's tricks: which of its reactions an account has seen on New task, so that finding them is
 * a quiet game (Settings > Nimbo). Only what is glad or playful is one. What reports trouble, such
 * as load, a failure or a lost connection, is none: finding those must not be a goal.
 *
 * Kept in this browser for each account, as the names below with the day each was found. Not part
 * of the first load of New task: `NimboMind.tsx` notes them (`useTricksKept.ts`).
 */

/** In the order of the list: its play, the task box, the page, the clock. */
export const TRICKS = [
  'poke',
  'spin',
  'rain',
  'stroke',
  'pickup',
  'fling',
  'dizzy',
  'tickle',
  'asleep',
  'long',
  'paste',
  'name',
  'polite',
  'file',
  'cleared',
  'reading',
  'theme',
  'juggling',
  'nightcap',
  'partyHat',
  'back',
  'milestone',
  'weather',
] as const;

export type Trick = (typeof TRICKS)[number];

/** The local day each trick was found, e.g. 2027-01-01. */
export type TricksFound = Readonly<Partial<Record<Trick, string>>>;

const NONE: TricksFound = {};
const isTrick = (name: string): name is Trick => (TRICKS as readonly string[]).includes(name);

function parse(saved: string | null): TricksFound {
  if (saved === null) return NONE;
  try {
    const kept: unknown = JSON.parse(saved);
    if (typeof kept !== 'object' || kept === null) return NONE;
    const found: Partial<Record<Trick, string>> = {};
    for (const [name, day] of Object.entries(kept)) {
      if (isTrick(name) && typeof day === 'string') found[name] = day;
    }
    return found;
  } catch {
    return NONE;
  }
}

/**
 * The tricks an account has found. Every tab follows a change, and a browser that refuses to store
 * it keeps it for the visit (`storedSetting.ts`).
 */
export const { storageKey: tricksStorageKey, useSetting: useTricksFound } =
  accountSetting<TricksFound>('agents.nimbo.tricks.', parse, JSON.stringify);

/** The trick each kind of play is (`PLAYED` of `play.ts`). */
export const PLAY_TRICKS: Record<NimboPlayed, Trick> = {
  poke: 'poke',
  spin: 'spin',
  stroke: 'stroke',
  tickle: 'tickle',
  fling: 'fling',
  dizzy: 'dizzy',
};

/** The trick a mood of its play is. No reaction has these moods (`reactions.ts`). */
export const MOOD_TRICKS: Partial<Record<string, Trick>> = {
  held: 'pickup',
  stormy: 'rain',
  asleep: 'asleep',
  dizzy: 'dizzy',
};

/** The reactions that are tricks, by the start of their ids (`sources/`). */
const REACTION_TRICKS: readonly (readonly [string, Trick])[] = [
  ['prompt.long', 'long'],
  ['prompt.veryLong', 'long'],
  ['prompt.paste', 'paste'],
  ['prompt.name', 'name'],
  ['prompt.polite', 'polite'],
  ['prompt.cleared', 'cleared'],
  ['file.caught', 'file'],
  ['reasoning.deepest', 'reading'],
  ['theme.', 'theme'],
  ['task.running', 'juggling'],
  ['time.late.', 'nightcap'],
  ['time.newYear.', 'partyHat'],
  ['time.back', 'back'],
  ['time.milestone.', 'milestone'],
];

/** The trick that the reaction of this id is, if it is one. */
export function trickOf(reaction: string | undefined): Trick | undefined {
  if (reaction === undefined) return undefined;
  return REACTION_TRICKS.find(([start]) => reaction.startsWith(start))?.[1];
}
