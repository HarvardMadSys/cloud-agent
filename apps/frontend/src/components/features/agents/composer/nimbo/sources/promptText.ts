'use client';

import { useEffect, useRef } from 'react';
import { useLocale } from '@/components/providers';
import { isComposingText } from '@/lib/keyboardShortcuts';
import type { TranslationKey } from '@/lib/i18n/translate';
import { enterSends } from '../../composerKeys';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';
import type { NimboRoom } from './index';
import {
  BIG_PASTE,
  CLEARED_FROM,
  isOnlySigns,
  LONG_AT,
  VERY_LONG_AT,
  wordsIn,
  type PromptWords,
} from './promptSigns';

/** After the last key, the text is searched for its name and a kind word. */
export const WORDS_AFTER_MS = 600;
/** After the last key, a text of only signs puzzles it. */
export const SIGNS_AFTER_MS = 1_500;

/** One of `lines`, so that it does not say the same words at every visit. */
export const oneOf = (lines: TranslationKey[]) =>
  lines[Math.floor(Math.random() * lines.length)] ?? lines[0]!;

const PROMPT = { priority: BAND.PROMPT } as const;
const LONG: NimboReaction = { ...PROMPT, id: 'prompt.long', mood: 'amazed', moodMs: 2_400 };
const VERY_LONG: NimboReaction = { ...LONG, id: 'prompt.veryLong' };
const PASTED: NimboReaction = { ...PROMPT, id: 'prompt.paste', mood: 'amazed', moodMs: 1_800 };
const PUZZLED: NimboReaction = { ...PROMPT, id: 'prompt.signs', mood: 'confused', moodMs: 2_400 };
const NOTHING: NimboReaction = { ...PUZZLED, id: 'prompt.nothing' };
const NAMED: NimboReaction = { ...PROMPT, id: 'prompt.name', mood: 'happy', moodMs: 1_800 };
const THANKED: NimboReaction = { ...PROMPT, id: 'prompt.polite', mood: 'happy', moodMs: 1_800 };
const CLEARED: NimboReaction = { ...PROMPT, id: 'prompt.cleared', mood: 'calm', moodMs: 1_800 };

/** What it may say to each. A kind word and a text of signs get its face alone. */
const SAYS: Record<string, TranslationKey[]> = {
  [LONG.id]: ['nimbo.prompt.long.1', 'nimbo.prompt.long.2'],
  [VERY_LONG.id]: ['nimbo.prompt.veryLong.1', 'nimbo.prompt.veryLong.2'],
  [PASTED.id]: ['nimbo.prompt.paste.1', 'nimbo.prompt.paste.2'],
  [NOTHING.id]: ['nimbo.prompt.nothing.1', 'nimbo.prompt.nothing.2'],
  [NAMED.id]: ['nimbo.prompt.name.1', 'nimbo.prompt.name.2'],
  [CLEARED.id]: ['nimbo.prompt.cleared.1', 'nimbo.prompt.cleared.2'],
};

/** What has been answered since the page was loaded, by id. */
const answered = new Set<string>();

/** For a test: as if the page had just been loaded. */
export function forgetPromptReactions() {
  answered.clear();
}

/** True the first time since the page was loaded. */
function firstTime(reaction: NimboReaction): boolean {
  if (answered.has(reaction.id)) return false;
  answered.add(reaction.id);
  return true;
}

/**
 * Calls `run` once the reader has stopped for `ms`. `touch` is called at every key and only notes
 * the time.
 */
function afterPause(ms: number, run: () => void) {
  let timer = 0;
  let last = 0;
  const tick = () => {
    const left = last + ms - Date.now();
    if (left > 0) {
      timer = window.setTimeout(tick, left);
      return;
    }
    timer = 0;
    run();
  };
  return {
    touch() {
      last = Date.now();
      if (!timer) timer = window.setTimeout(tick, ms);
    },
    stop: () => window.clearTimeout(timer),
  };
}

/** The Run of the task box `box` is in, which is off while there is nothing to run. */
const runOf = (box: HTMLElement) =>
  box.parentElement?.querySelector<HTMLButtonElement>('button.ui-button-primary') ?? null;

/**
 * Watches what the reader does in `box` and tells `tell`. At a key it compares two lengths; the
 * text itself is read at a pause.
 */
function watchPrompt(
  box: HTMLTextAreaElement,
  say: (reaction: NimboReaction) => void,
  show: (reaction: NimboReaction) => void,
  locale: () => string,
) {
  // A face without words comes apart from a line, so that it does not take the place of a line
  // that still waits to be said.
  const fire = (reaction: NimboReaction) => {
    const lines = SAYS[reaction.id];
    if (lines) say({ ...reaction, says: oneOf(lines) });
    else show(reaction);
  };
  /** The length after the last change the reader made, and before the one being made. */
  let seen = box.value.length;
  let before: number | null = null;
  /** The longest the text has been since it was last empty. */
  let peak = seen;
  /** The words that were in the text before the reader's last keys. */
  let had: PromptWords = wordsIn(box.value, locale());
  let puzzled = false;

  const words = afterPause(WORDS_AFTER_MS, () => {
    if (answered.has(NAMED.id) && answered.has(THANKED.id)) return;
    const has = wordsIn(box.value, locale());
    const [named, thanked] = [has.name && !had.name, has.polite && !had.polite];
    had = has;
    if (named && firstTime(NAMED)) fire(NAMED);
    else if (thanked && firstTime(THANKED)) fire(THANKED);
  });
  const signs = afterPause(SIGNS_AFTER_MS, () => {
    const only = isOnlySigns(box.value);
    if (only && !puzzled) fire(PUZZLED);
    puzzled = only;
  });

  const lengthened = (was: number, now: number, pasted: boolean) => {
    // A big paste is answered as a paste, once, and never as a long text too.
    if (pasted && now - was >= BIG_PASTE) {
      if (firstTime(PASTED)) fire(PASTED);
    } else if (was < VERY_LONG_AT && now >= VERY_LONG_AT && firstTime(VERY_LONG)) fire(VERY_LONG);
    else if (was < LONG_AT && now >= LONG_AT && now < VERY_LONG_AT && firstTime(LONG)) fire(LONG);
  };
  /** The words of a text that the reader did not type are not new. */
  const notTyped = () => {
    had = wordsIn(box.value, locale());
  };
  const changing = () => {
    before = box.value.length;
    if (before === seen) return;
    // Something else changed the text since the reader's last key.
    notTyped();
    peak = before;
  };
  const changed = (event: Event) => {
    const was = before ?? seen;
    const now = box.value.length;
    before = null;
    seen = now;
    words.touch();
    signs.touch();
    const kind = (event as InputEvent).inputType ?? '';
    const pasted = kind.startsWith('insertFromPaste');
    if (pasted || kind === 'insertFromDrop') notTyped();
    if (now > was) lengthened(was, now, pasted);
    peak = Math.max(peak, was, now);
    if (now > 0) return;
    if (peak >= CLEARED_FROM && firstTime(CLEARED)) fire(CLEARED);
    peak = 0;
  };
  const empty = () => box.value.trim() === '';
  const pressed = (event: KeyboardEvent) => {
    const runs = event.key === 'Enter' && !event.shiftKey && !event.altKey && enterSends(event);
    if (runs && !event.repeat && !isComposingText(event) && empty()) fire(NOTHING);
  };
  const pointed = (event: PointerEvent) => {
    const run = runOf(box);
    if (run?.disabled && event.target instanceof Node && run.contains(event.target) && empty()) {
      fire(NOTHING);
    }
  };

  box.addEventListener('beforeinput', changing);
  box.addEventListener('input', changed);
  box.addEventListener('keydown', pressed);
  document.addEventListener('pointerdown', pointed, true);
  return () => {
    words.stop();
    signs.stop();
    box.removeEventListener('beforeinput', changing);
    box.removeEventListener('input', changed);
    box.removeEventListener('keydown', pressed);
    document.removeEventListener('pointerdown', pointed, true);
  };
}

/**
 * Nimbo answers what the reader does in the task box: a long text, a big paste, its own name, a
 * kind word, a text of only signs, Run with nothing to run, and a long text deleted. A draft that
 * was there when the page opened, and a text that something else put in the box, are not answered.
 */
export function usePromptText({ taskBox }: Pick<NimboRoom, 'taskBox'>): (NimboReaction | null)[] {
  const [said, say] = useNimboMoment();
  const [shown, show] = useNimboMoment();
  const { locale } = useLocale();
  const spoken = useRef(locale);
  spoken.current = locale;
  useEffect(() => {
    const box = taskBox.current;
    return box ? watchPrompt(box, say, show, () => spoken.current) : undefined;
  }, [taskBox, say, show]);
  return [said, shown];
}
