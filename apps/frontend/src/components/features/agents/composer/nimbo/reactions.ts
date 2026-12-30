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
 *    ones, the later. A hat that a lower one `keepsOn` stays on with it.
 *    While it says a line, it looks as that line's reaction has it, unless one of a higher band
 *    lasts: it does not speak of its book while it juggles. The reader's play comes before any
 *    of it (`feels` in `useNimbo.ts`): held, in a trick, in its rain and rainbow and in the cheer
 *    on Run, it shows that and the reaction after. Left alone it also falls asleep over a
 *    reaction, and a new one wakes it. Only a reaction in the `SERVICE` band keeps it awake, so
 *    that a reader who comes back sees it.
 *  - It says one line at a time, the highest that waits, and what `informs` before the rest. An
 *    id is said once until the page is loaded again, or once for each happening with `repeats`.
 *    A mood that lasts `moodMs` counts again from when its line is said, so a line that had to
 *    wait comes with its face.
 *    A line stays `lineMs` and waits while the pointer is over it, also after its source has
 *    dropped it. After a line ends or is sent away, `SILENCE_MS` pass before the next. A line
 *    that `informs` waits for neither the silence nor a line that does not inform, which it
 *    replaces, and is said with "Nimbo talks" off too. One that `answers` a choice does not wait
 *    for them either.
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
   * What it wears stays on with whatever a higher reaction has: its face, and what that one
   * wears. For a hat, which would else come off and on at every face it makes; not for a book.
   */
  keepsOn?: boolean;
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
  /**
   * True when the line answers a choice the reader made just now, so that a newcomer hears it too
   * (`hushed`). It is still not said with "Nimbo talks" off.
   */
  answers?: boolean;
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

const bandOf = ({ priority }: NimboReaction) => Math.floor(priority / 100);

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

/**
 * How it looks, of the reactions that still last, while it says `line`, and what it wears then.
 */
function lookOf(lasting: NimboReaction[], line: NimboReaction | null) {
  // A hat stays on with whatever else it has, and under any face: it is never the look itself.
  const isHat = ({ wears, keepsOn, mood }: NimboReaction) =>
    Boolean(wears && keepsOn) && mood === undefined;
  const hat = first(lasting.filter(isHat));
  const looks = lasting.filter(
    (reaction) => !isHat(reaction) && (reaction.mood !== undefined || reaction.wears),
  );
  const highest = first(looks);
  // Its words and its look belong together: what it is saying shows over the rest of its band.
  const speaks = line && looks.includes(line) ? line : undefined;
  const look = speaks && highest && bandOf(highest) <= bandOf(speaks) ? speaks : highest;
  const both = [hat, look].filter((reaction) => reaction !== undefined);
  const worn = both.flatMap(({ wears }) => wears ?? []);
  return {
    look,
    newest: look ?? hat,
    wears: worn.length > 0 ? worn.join('+') : undefined,
    shows: both.length > 0 ? both.map(({ id }) => id).join('+') : undefined,
  };
}

/**
 * Whether Nimbo is off its seat, in the reader's hand, in flight, still to land or at a panel it
 * looks over: a line would point at the empty seat. Read off Nimbo itself, as its play, `Nimbo.tsx`
 * and `peek.ts` set them.
 */
const NIMBO = 'button.ui-nimbo';
const OFF_SEAT = ['data-mood', 'data-flying', 'data-landing', 'data-away'];
/** At a panel it looks over (`peek.ts`). */
const isAway = () => document.querySelector(NIMBO)?.hasAttribute('data-away') === true;
function offSeat(): boolean {
  const nimbo = document.querySelector(NIMBO);
  return nimbo?.matches('[data-mood=held], [data-flying], [data-landing], [data-away]') === true;
}
function useOffSeat(): boolean {
  const [off, setOff] = useState(offSeat);
  useEffect(() => {
    const nimbo = document.querySelector(NIMBO);
    if (!nimbo) return undefined;
    const read = () => setOff(offSeat());
    read();
    const watch = new MutationObserver(read);
    watch.observe(nimbo, { attributes: true, attributeFilter: OFF_SEAT });
    return () => watch.disconnect();
  }, []);
  return off;
}

export interface NimboSays {
  reaction: NimboReaction;
  text: string;
}

export interface NimboShows {
  feels?: NimboMood;
  /** When the reaction it feels this about came: a new one wakes it, also with the same mood. */
  since?: number;
  /** What it wears, by name. A hat it keeps on comes first, joined to the rest by `+`. */
  wears?: string;
  /** The id of the reaction it looks like. With a hat it keeps on, the hat's first, and a `+`. */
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
 * says only what informs, and while `hushed` that and what `answers` a choice. While `quiet` (its
 * weather bubble is open) it says nothing, nor while it is off its seat (`offSeat`).
 */
export function useNimboReactions(
  sources: (NimboReaction | null)[],
  {
    talks = true,
    hushed = false,
    quiet: asked = false,
  }: { talks?: boolean; hushed?: boolean; quiet?: boolean } = {},
): NimboShows {
  const t = useT();
  const away = useOffSeat();
  const quiet = asked || away;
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
  const { look, newest, wears, shows } = lookOf(lasting, line);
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

  const allowed = ({ informs, answers }: NimboReaction) =>
    informs || (talks && (answers || !hushed));
  const unsaid = present.filter(
    (reaction) => reaction.says && allowed(reaction) && !wasSaid(reaction),
  );
  // What informs goes first, so that it never waits behind a line that does not.
  const waits =
    first(unsaid.filter(({ informs }) => informs)) ??
    first(unsaid.filter(({ answers }) => answers)) ??
    first(unsaid);
  // What waits may be said now, at the end of the silence (`drawn`), or after this line.
  useEffect(() => {
    if (!waits || quiet) return undefined;
    const saying = shown.current;
    // What the reader needs, or has just asked for by a choice, waits for no small talk.
    const matters = waits.informs || waits.answers;
    if (saying && !(matters && !saying.informs)) return undefined;
    const silent = matters ? 0 : said.silentUntil - Date.now();
    if (silent > 0) {
      const timer = window.setTimeout(again, silent);
      return () => window.clearTimeout(timer);
    }
    said.ids.add(waits.id);
    said.happenings.add(waits);
    // Its mood comes with its words: a line that waited for its turn has it from now.
    if (waits.mood !== undefined && waits.moodMs !== undefined) arrived.set(waits, Date.now());
    waits.onSaid?.();
    shown.current = waits;
    setLine(waits);
    hold(false);
    return undefined;
  }, [waits, quiet, line, drawn]);

  const unwanted = line !== null && (quiet || !allowed(line));
  useEffect(() => {
    if (!unwanted) return;
    // It went to look at something: what the reader needs to know is said once it is back.
    if (line?.informs && isAway()) {
      said.ids.delete(line.id);
      said.happenings.delete(line);
    }
    dismiss();
  }, [unwanted, line, dismiss]);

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
    since: newest && arrived.get(newest),
    wears,
    shows,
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
  /** The last one fired: an earlier one no longer moves the timer. */
  const last = useRef<NimboReaction>();
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const fire = useCallback((next: NimboReaction) => {
    const lasts = Math.max(next.moodMs ?? MOMENT_WAITS_MS, next.says ? MOMENT_WAITS_MS : 0);
    const stay = () => {
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setMoment(null), lasts);
    };
    const moment: NimboReaction = {
      ...next,
      // Said after a wait, it stays for its mood, which comes with its line.
      onSaid: () => {
        next.onSaid?.();
        if (last.current === moment) stay();
      },
    };
    last.current = moment;
    setMoment(moment);
    stay();
  }, []);
  return [moment, fire];
}
