'use client';

import { useEffect } from 'react';
import { DARK_CLASS } from '@/lib/theme';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';

/** It blinks twice for this long (`ui-nimbo-blink-twice`), and then shows what it makes of it. */
export const BLINKS_MS = 560;
const priority = BAND.AMBIENT + 10;

const BLINKS: NimboReaction = { id: 'theme.blink', wears: 'blink', moodMs: BLINKS_MS, priority };
const DARK: NimboReaction = { id: 'theme.dark', mood: 'amazed', moodMs: 1_200, priority };
const LIGHT: NimboReaction = { id: 'theme.light', mood: 'happy', moodMs: 1_200, priority };

/**
 * When the theme changes while the page is open, Nimbo blinks twice at the new light, is amazed
 * at the dark and glad of the light. It says nothing.
 */
export function useThemeChange(): NimboReaction | null {
  const [moment, fire] = useNimboMoment();
  useEffect(() => {
    const root = document.documentElement;
    let dark = root.classList.contains(DARK_CLASS);
    let then = 0;
    const observer = new MutationObserver(() => {
      const now = root.classList.contains(DARK_CLASS);
      if (now === dark) return;
      dark = now;
      window.clearTimeout(then);
      fire(BLINKS);
      then = window.setTimeout(() => fire(now ? DARK : LIGHT), BLINKS_MS);
    });
    observer.observe(root, { attributes: true, attributeFilter: ['class'] });
    return () => {
      observer.disconnect();
      window.clearTimeout(then);
    };
  }, [fire]);
  return moment;
}
