'use client';

import { useEffect } from 'react';
import type { TranslationKey } from '@/lib/i18n/translate';
import { PLAYED, type NimboPlayed } from '../play';
import { BAND, useNimboMoment } from '../reactions';

// What it says of a tickle, after a flight and after a dizzy spell: each once in a visit, in one
// of its wordings.
const LINES: Partial<Record<string, TranslationKey[]>> = {
  tickle: ['nimbo.says.tickle.1', 'nimbo.says.tickle.2', 'nimbo.says.tickle.3'],
  fling: ['nimbo.says.fling.1', 'nimbo.says.fling.2', 'nimbo.says.fling.3'],
  dizzy: ['nimbo.says.dizzy.1', 'nimbo.says.dizzy.2', 'nimbo.says.dizzy.3'],
};

/** Nimbo has a word for the play that goes beyond a poke. How it looks is its own (`play.ts`). */
export function usePlayLines() {
  const [moment, fire] = useNimboMoment();
  useEffect(() => {
    const played = (event: Event) => {
      const how = (event as CustomEvent<NimboPlayed>).detail;
      const lines = Object.hasOwn(LINES, how) ? LINES[how] : undefined;
      if (!lines) return;
      const says = lines[Math.floor(Math.random() * lines.length)]!;
      fire({ id: `play.${how}`, says, priority: BAND.PLAY });
    };
    document.addEventListener(PLAYED, played);
    return () => document.removeEventListener(PLAYED, played);
  }, [fire]);
  return moment;
}
