import { aside } from '../aside';
import type { ComponentType } from 'react';
import { Keepsake } from './keepsake';

/**
 * Something Nimbo wears or holds, drawn in the units of its picture (`viewBox="0 0 120 104"`).
 * `behind` lies under all of it and stays still. `front` is the last part of its body, over the
 * scarf, and moves with the body as it breathes and tilts.
 */
export interface NimboProp {
  behind?: ComponentType;
  front?: ComponentType;
}

// One line for each, by the name a reaction `wears`. A drawing is a file of its own here that
// exports its parts, and comes with the first reaction that wears it. This list is no part of the
// first load either (`reactionArt.tsx`).
export const NIMBO_PROPS: Record<string, NimboProp> = {
  book: { front: aside(() => import('./book').then((parts) => parts.Book)) },
  blink: { front: aside(() => import('./blink').then((parts) => parts.Blink)) },
  // Here with the list: it is under way as soon as it is worn, and too small for a file of its own.
  keepsake: { front: Keepsake },
  flower: { front: aside(() => import('./flower').then((parts) => parts.Flower)) },
  papers: { behind: aside(() => import('./papers').then((parts) => parts.Papers)) },
  juggling1: { front: aside(() => import('./juggling').then((parts) => parts.OneBall)) },
  juggling2: { front: aside(() => import('./juggling').then((parts) => parts.TwoBalls)) },
  juggling3: { front: aside(() => import('./juggling').then((parts) => parts.ThreeBalls)) },
  nightcap: { front: aside(() => import('./nightcap').then((parts) => parts.Nightcap)) },
  partyHat: { front: aside(() => import('./partyHat').then((parts) => parts.PartyHat)) },
};
