'use client';

import { AppRouterContext } from 'next/dist/shared/lib/app-router-context.shared-runtime';
import { useContext, useEffect, useRef, useState } from 'react';
import { SETTINGS_PATHS } from '@/components/features/settings/navigation';
import { BAND, type NimboReaction } from '../reactions';
import { noteSeen, recallSeen } from '../seen';
import { TRICK_FOUND, type TrickFound } from '../useTricksKept';
import type { NimboRoom } from '.';

/** From this many tricks found, it tells where it keeps them. */
export const TRICKS_TO_TELL = 3;
/** It waits this long after the trick, and after the reader's hand has left it, to say so. */
export const TELLS_AFTER_MS = 1_500;
/** Its line waits this long for its turn behind another line, and the silence after that one. */
export const TELLS_WITHIN_MS = 45_000;
/** Where the list of its tricks is (`settings/NimboSettings.tsx`). */
export const TRICKS_HREF = `${SETTINGS_PATHS.profile}#settings-nimbo`;

/**
 * Once for each account, when the reader has just found their third trick or a later one, Nimbo
 * says where it keeps them, and its line opens that list. It waits for the hand to leave it,
 * since a poke sends a line away, and says nothing in its sleep. The trick's own line goes first.
 * A line that found no turn is tried again at the next trick.
 */
export function useTricksTold({ account }: Pick<NimboRoom, 'account'>) {
  // The router from its context: `useRouter` throws where there is none (`ownTasks.ts`).
  const router = useContext(AppRouterContext);
  const opens = useRef(router);
  opens.current = router;
  const [line, setLine] = useState<NimboReaction | null>(null);
  useEffect(() => {
    let waits: number | undefined;
    let drops: number | undefined;
    /** Nimbo is under the reader's finger or in their hand. */
    let pressed = false;
    const tell = () => {
      waits = undefined;
      // Where nothing is kept it would say so at every third trick, so it does not.
      const seen = recallSeen(account);
      if (!seen || seen.tricks) return;
      window.clearTimeout(drops);
      setLine({
        id: 'tricks.kept',
        mood: 'happy',
        moodMs: 1_800,
        says: 'nimbo.tricks.kept',
        priority: BAND.PLAY,
        onSaid: () => {
          noteSeen(account, (kept) => ({ ...kept, tricks: true }));
          // Said, it stays as long as any line: only its wait for a turn ends here.
          window.clearTimeout(drops);
          setLine(null);
        },
        onPress: () => opens.current?.push(TRICKS_HREF),
      });
      drops = window.setTimeout(() => setLine(null), TELLS_WITHIN_MS);
    };
    const wait = () => {
      window.clearTimeout(waits);
      waits = window.setTimeout(tell, TELLS_AFTER_MS);
    };
    const found = (event: Event) => {
      const { trick, count } = (event as CustomEvent<TrickFound>).detail;
      if (count < TRICKS_TO_TELL || trick === 'asleep') return;
      if (pressed) waits = -1;
      else wait();
    };
    const onNimbo = (event: Event) =>
      event.target instanceof Element && event.target.closest('.ui-nimbo') !== null;
    const down = (event: Event) => {
      if (!onNimbo(event)) return;
      pressed = true;
      // What waited starts to wait again when the hand has left.
      if (waits !== undefined) {
        window.clearTimeout(waits);
        waits = -1;
      }
    };
    const up = () => {
      if (!pressed) return;
      pressed = false;
      if (waits !== undefined) wait();
    };
    document.addEventListener(TRICK_FOUND, found);
    document.addEventListener('pointerdown', down, true);
    document.addEventListener('pointerup', up, true);
    document.addEventListener('pointercancel', up, true);
    return () => {
      window.clearTimeout(waits);
      window.clearTimeout(drops);
      document.removeEventListener(TRICK_FOUND, found);
      document.removeEventListener('pointerdown', down, true);
      document.removeEventListener('pointerup', up, true);
      document.removeEventListener('pointercancel', up, true);
      setLine(null);
    };
  }, [account]);
  return line;
}
