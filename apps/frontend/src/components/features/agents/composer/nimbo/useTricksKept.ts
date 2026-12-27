'use client';

import { useCallback, useEffect, useRef } from 'react';
import { MOOD_TRICKS, PLAY_TRICKS, trickOf, useTricksFound, type Trick } from './found';
import { dayOf } from './localClock';
import { PLAYED, type NimboPlayed } from './play';

/** Sent from the document as a trick is found for the first time, with a `TrickFound`. */
export const TRICK_FOUND = 'nimbo-trick-found';

export interface TrickFound {
  trick: Trick;
  /** How many the account has found with it. */
  count: number;
}

/** Nimbo on the task box, as `hop.ts` finds it. */
const SEATED = 'button.ui-nimbo:not(.ui-nimbo-standing)';

/**
 * Notes each trick the reader finds (`found.ts`), in one place for all of them: what the engine
 * shows and says (`shows` and `says` are ids of reactions; `shows` may be two, joined by `+`),
 * the play Nimbo tells of, and the moods and the weather its button shows. A trick counts when it
 * happened in front of the reader, so nothing is noted in a tab that is not in view.
 */
export function useTricksKept(account: string | undefined, shows?: string, says?: string) {
  const [, change] = useTricksFound(account);
  const note = useCallback(
    (trick: Trick | undefined) => {
      if (trick === undefined || document.hidden) return;
      let count = 0;
      change((found) => {
        if (found[trick] !== undefined) return found;
        const next = { ...found, [trick]: dayOf(new Date()) };
        count = Object.keys(next).length;
        return next;
      });
      if (count === 0) return;
      const detail: TrickFound = { trick, count };
      document.dispatchEvent(new CustomEvent(TRICK_FOUND, { detail }));
    },
    [change],
  );

  const engine = useRef<(string | undefined)[]>([]);
  // A hat it keeps on shows together with another reaction (`shows` in `reactions.ts`).
  engine.current = [...(shows?.split('+') ?? []), says];
  useEffect(() => {
    engine.current.forEach((id) => note(trickOf(id)));
  }, [note, shows, says]);

  useEffect(() => {
    const played = (event: Event) => {
      const how = (event as CustomEvent<NimboPlayed>).detail;
      if (Object.hasOwn(PLAY_TRICKS, how)) note(PLAY_TRICKS[how]);
    };
    const button = document.querySelector<HTMLElement>(SEATED);
    const look = () => {
      if (!button) return;
      note(MOOD_TRICKS[button.dataset.mood ?? '']);
      if (button.dataset.sky) note('weather');
    };
    /** What it showed while the tab was away is still there to see. */
    const shown = () => {
      look();
      engine.current.forEach((id) => note(trickOf(id)));
    };
    look();
    const observer = new MutationObserver(look);
    if (button) {
      observer.observe(button, { attributes: true, attributeFilter: ['data-mood', 'data-sky'] });
    }
    document.addEventListener(PLAYED, played);
    document.addEventListener('visibilitychange', shown);
    return () => {
      observer.disconnect();
      document.removeEventListener(PLAYED, played);
      document.removeEventListener('visibilitychange', shown);
    };
  }, [note]);
}
