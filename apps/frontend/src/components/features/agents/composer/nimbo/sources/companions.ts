'use client';

import { useEffect, useSyncExternalStore } from 'react';
import {
  onCompanionChosen,
  onShelf,
  openShelf,
} from '@/components/features/profile/companionEvents';
import { useT } from '@/components/providers';
import '@/lib/i18n/dictionaries/companions';
import { hop } from '../hop';
import { backHome, peekOver } from '../peek';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';
import { oneOf } from './promptText';

/** Over what the task box brings: the companions are what the reader looks at now. */
const CURIOUS: NimboReaction = {
  id: 'companion.peek',
  mood: 'amazed',
  priority: BAND.PROMPT + 20,
};

/**
 * Nimbo comes to look over the edge of the companions while they are open, and is glad of the one
 * the reader chooses, back on its seat and once it is saved.
 */
export function useCompanions(): NimboReaction | null {
  const t = useT();
  const [moment, fire] = useNimboMoment();
  const shelf = useSyncExternalStore(onShelf, openShelf, () => null);
  useEffect(() => (shelf ? peekOver(shelf) : undefined), [shelf]);
  useEffect(() => {
    let here = true;
    const stop = onCompanionChosen((companion) => {
      void backHome().then(() => {
        if (!here) return;
        hop();
        fire({
          id: 'companion.chosen',
          mood: 'happy',
          moodMs: 2_400,
          says: oneOf(['nimbo.companion.1', 'nimbo.companion.2', 'nimbo.companion.3']),
          values: { name: t(`companion.${companion}`) },
          answers: true,
          repeats: true,
          priority: BAND.PROMPT + 10,
        });
      });
    });
    return () => {
      here = false;
      stop();
    };
  }, [fire, t]);
  return shelf ? CURIOUS : moment;
}
