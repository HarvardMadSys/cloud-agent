'use client';

import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { NimboMood } from './NimboArt';

/*
 * How Nimbo takes what happens around it: a face, a line it says, something it wears.
 *
 * A source is a hook that returns a `NimboReaction` or null. `useNimboSources` in
 * `sources/index.ts` lists them, and `useNimboReactions` picks what shows. None of this is part of
 * the page's first load (`NimboMind.tsx`), and a line's words go in the `nimbo` dictionary.
 *
 * A reaction is told apart by the object itself. A new object is a new happening, and so is one
 * that returns after its source dropped it: its `moodMs` counts from the render that first
 * returned it, and it may say its line. So:
 *
 *  - A state returns the same object for as long as it holds, and null after it.
 *
 *      const LONG = { id: 'prompt.long', mood: 'amazed', moodMs: 2_400, priority: BAND.PROMPT };
 *      function useLongPrompt(length: number): NimboReaction | null {
 *        return length > 1_200 ? LONG : null;
 *      }
 *
 *  - An event is fired with `useNimboMoment`, which returns a new object each time and drops it
 *    when its mood has passed, or after `MOMENT_WAITS_MS` if its line could not be said by then
 *    (`sources/backAfterAway.ts` is the one to copy):
 *
 *      const [moment, fire] = useNimboMoment();
 *      useEffect(() => whenSaved(() => fire(SAVED)), [fire]);
 *      return moment;
 *
 * What shows:
 *
 *  - Its look is the mood and the `wears` of the highest reaction that still lasts; of two equal
 *    ones, the later. The reader's play comes before any of it (`feels` in `useNimbo.ts`): held, in
 *    a trick, in its rain and rainbow and in the cheer on Run, it shows that and the reaction
 *    after. Left alone it also falls asleep over a reaction, and a new one wakes it. Only a
 *    reaction in the `SERVICE` band keeps it awake, so that a reader who comes back sees it.
 *  - It says one line at a time, the highest that waits, and what `informs` before the rest. An
 *    id is said once until the page is loaded again, or once for each happening with `repeats`.
 *    A line stays `lineMs` and waits while the pointer is over it, also after its source has
 *    dropped it. After a line ends or is sent away, `SILENCE_MS` pass before the next. A line
 *    that `informs` waits for neither the silence nor a line that does not inform, which it
 *    replaces, and is said with "Nimbo talks" off too.
 *  - The bubble is above the task box and beside Nimbo, where the heading is. Text it would lie
 *    on makes way for as long as it is open (`useSpeaksInPlace.ts`). A line has room for about 70
 *    characters, which are two lines.
 */

export interface NimboReaction {
  /** Stable name, e.g. 'prompt.long'. Also the key for "said once". */
  id: string;
  mood?: NimboMood;
  /** How long the mood lasts. Omitted: for as long as the source returns this reaction. */
  moodMs?: number;
  says?: TranslationKey;
  values?: Record<string, string | number>;
  /**
   * True when the line tells the reader something they need (load, a failure). Only these are
   * read out by screen readers.
   */
  informs?: boolean;
  /**
   * An extra drawn with it (a book, a party hat ...), by name from the registry in `nimbo/props/`.
   */
  wears?: string;
  /**
   * Pressing the bubble does this (e.g. open a finished task). Then the bubble is a button with an
   * accessible name.
   */
  onPress?: () => void;
  /**
   * Called as its line is said, for a source that keeps what was said beyond this visit. A line
   * that waited and was dropped has not been said.
   */
  onSaid?: () => void;
  /**
   * Higher wins when several hold. Use the exported bands:
   * PLAY < AMBIENT < PROMPT < GREETING < SERVICE.
   */
  priority: number;
  /** May be said again in the same visit. Default: each id is said once per page visit. */
  repeats?: boolean;
}

/** Where a `priority` belongs. A source may add less than 100 to order its own reactions. */
export const BAND = {
  /** An answer to the reader's play with it. */
  PLAY: 100,
  /** The hour, the season, how long the page has been open. */
  AMBIENT: 200,
  /** What the reader writes in the task box. */
  PROMPT: 300,
  /** The reader arrives or comes back. */
  GREETING: 400,
  /** The state of the service: load, a failure, a finished task. */
  SERVICE: 500,
} as const;

/** Between the end of any line and the start of the next that does not inform. */
export const SILENCE_MS = 20_000;
/** A moment whose line could not be said within this is dropped unsaid. */
export const MOMENT_WAITS_MS = 6_000;
/** After the pointer leaves a line, it stays at least this long. */
const STAYS_AFTER_POINTER_MS = 1_500;

/** How long a line of these words stays. */
export const lineMs = (words: string) => Math.min(9_000, 4_000 + 60 * words.length);

/** When each happening was first returned. */
const arrived = new WeakMap<NimboReaction, number>();
/** What has been said since the page was loaded. */
const said = { ids: new Set<string>(), happenings: new WeakSet<NimboReaction>(), silentUntil: 0 };

/** For a test: as if the page had just been loaded. */
export function forgetNimboLines() {
  said.ids.clear();
  said.happenings = new WeakSet();
  said.silentUntil = 0;
}

const wasSaid = (reaction: NimboReaction) =>
  said.happenings.has(reaction) || (!reaction.repeats && said.ids.has(reaction.id));

const moodEnds = (reaction: NimboReaction) =>
  reaction.moodMs === undefined ? Infinity : (arrived.get(reaction) ?? 0) + reaction.moodMs;

/** The highest of `reactions`, and of equal ones the later. */
function first(reactions: NimboReaction[]): NimboReaction | undefined {
  return reactions.reduce<NimboReaction | undefined>((best, next) => {
    if (!best || next.priority > best.priority) return next;
    const later = (arrived.get(next) ?? 0) >= (arrived.get(best) ?? 0);
    return next.priority === best.priority && later ? next : best;
  }, undefined);
}

export interface NimboSays {
  reaction: NimboReaction;
  text: string;
}

export interface NimboShows {
  feels?: NimboMood;
  /** When the reaction it feels this about came: a new one wakes it, also with the same mood. */
  since?: number;
  wears?: string;
  /** The id of the reaction it looks like. */
  shows?: string;
  /** What it feels keeps it from falling asleep. */
  wakeful: boolean;
  line: NimboSays | null;
  /** Ends the line. */
  dismiss: () => void;
  /** The line waits while the pointer is over it. */
  hold: (held: boolean) => void;
}

/**
 * Picks what Nimbo shows of `sources`, by the rules at the top of this file. With `talks` off it
 * says only what informs; while `quiet` (its weather bubble is open) it says nothing.
 */
export function useNimboReactions(
  sources: (NimboReaction | null)[],
  { talks = true, quiet = false }: { talks?: boolean; quiet?: boolean } = {},
): NimboShows {
  const t = useT();
  const [drawn, again] = useReducer((count: number) => count + 1, 0);
  const [line, setLine] = useState<NimboReaction | null>(null);
  const [held, hold] = useState(false);
  const now = Date.now();
  const present = sources.filter((reaction) => reaction !== null);
  for (const reaction of present) if (!arrived.has(reaction)) arrived.set(reaction, now);
  // What a source dropped is new when it returns, also if it is the same object.
  const before = useRef<NimboReaction[]>([]);
  useEffect(() => {
    for (const gone of before.current) {
      if (present.includes(gone)) continue;
      arrived.delete(gone);
      said.happenings.delete(gone);
    }
    before.current = present;
  });
  // As it leaves the page, every source has dropped its reaction, and a line cut short has ended.
  useEffect(
    () => () => {
      for (const gone of before.current) {
        arrived.delete(gone);
        said.happenings.delete(gone);
      }
      if (shown.current) said.silentUntil = Date.now() + SILENCE_MS;
    },
    [],
  );

  const lasting = present.filter((reaction) => now < moodEnds(reaction));
  const look = first(lasting.filter(({ mood, wears }) => mood !== undefined || wears));
  const nextEnd = Math.min(...lasting.map(moodEnds));
  useEffect(() => {
    if (nextEnd === Infinity) return undefined;
    // Asked again after each draw (`drawn`): a timer may be a moment early.
    const timer = window.setTimeout(again, Math.max(1, nextEnd - Date.now()));
    return () => window.clearTimeout(timer);
  }, [nextEnd, drawn]);

  // What is being said, set as it is said: another draw may come before `line` has it, and the
  // next line must not be said, and spent, in its place.
  const shown = useRef<NimboReaction | null>(null);

  const dismiss = useCallback(() => {
    const ended = shown.current;
    if (!ended) return;
    said.silentUntil = Date.now() + SILENCE_MS;
    shown.current = null;
    setLine(null);
    hold(false);
  }, []);

  const unsaid = present.filter(
    (reaction) => reaction.says && (reaction.informs || talks) && !wasSaid(reaction),
  );
  // What informs goes first, so that it never waits behind a line that does not.
  const waits = first(unsaid.filter(({ informs }) => informs)) ?? first(unsaid);
  // What waits may be said now, at the end of the silence (`drawn`), or after this line.
  useEffect(() => {
    if (!waits || quiet) return undefined;
    const saying = shown.current;
    if (saying && !(waits.informs && !saying.informs)) return undefined;
    const silent = waits.informs ? 0 : said.silentUntil - Date.now();
    if (silent > 0) {
      const timer = window.setTimeout(again, silent);
      return () => window.clearTimeout(timer);
    }
    said.ids.add(waits.id);
    said.happenings.add(waits);
    waits.onSaid?.();
    shown.current = waits;
    setLine(waits);
    hold(false);
    return undefined;
  }, [waits, quiet, line, drawn]);

  const unwanted = line !== null && (quiet || !(line.informs || talks));
  useEffect(() => {
    if (unwanted) dismiss();
  }, [unwanted, dismiss]);

  const text = line?.says ? t(line.says, line.values) : '';
  /** How much longer the line stays. */
  const left = useRef(0);
  useEffect(() => {
    left.current = lineMs(text);
    // The words of a line do not change while it is shown.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [line]);
  useEffect(() => {
    if (!line || held) return undefined;
    const started = Date.now();
    const timer = window.setTimeout(dismiss, left.current);
    return () => {
      window.clearTimeout(timer);
      left.current = Math.max(STAYS_AFTER_POINTER_MS, left.current - (Date.now() - started));
    };
  }, [line, held, dismiss]);

  return {
    feels: look?.mood,
    since: look && arrived.get(look),
    wears: look?.wears,
    shows: look?.id,
    wakeful: look !== undefined && look.priority >= BAND.SERVICE,
    line: line ? { reaction: line, text } : null,
    dismiss,
    hold,
  };
}

/**
 * A reaction to something that happens once. `fire` shows it as a new happening, also when it is
 * given the same object twice. Its mood lasts `moodMs`, or else `MOMENT_WAITS_MS`.
 */
export function useNimboMoment(): [NimboReaction | null, (moment: NimboReaction) => void] {
  const [moment, setMoment] = useState<NimboReaction | null>(null);
  const timer = useRef<number>();
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const fire = useCallback((next: NimboReaction) => {
    window.clearTimeout(timer.current);
    setMoment({ ...next });
    const lasts = Math.max(next.moodMs ?? MOMENT_WAITS_MS, next.says ? MOMENT_WAITS_MS : 0);
    timer.current = window.setTimeout(() => setMoment(null), lasts);
  }, []);
  return [moment, fire];
}
