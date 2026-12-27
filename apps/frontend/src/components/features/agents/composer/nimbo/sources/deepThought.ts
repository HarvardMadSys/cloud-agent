'use client';

import { useEffect, useRef, useState } from 'react';
import type { ModelEffortOfferApi } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';

/** The reasoning level the reader chose (`''` is Auto), and what the chosen model offers. */
export interface NimboReasoning {
  effort: string;
  offer: ModelEffortOfferApi | null;
}

// From least to most, as the providers name them. A level not listed here ranks by its place in
// the offer.
const ORDER = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'];

/** Whether `effort` is the highest level the chosen model offers. Auto never is. */
export function isDeepest({ effort, offer }: NimboReasoning): boolean {
  if (!effort || offer?.status !== 'supported' || !offer.levels.includes(effort)) return false;
  const rank = (level: string) => {
    const known = ORDER.indexOf(level);
    return known >= 0 ? known : offer.levels.indexOf(level) - offer.levels.length;
  };
  return offer.levels.every((level) => rank(level) <= rank(effort));
}

const READS: NimboReaction = { id: 'reasoning.deepest', wears: 'book', priority: BAND.AMBIENT };

const LINES: TranslationKey[] = [
  'nimbo.says.deepThought.1',
  'nimbo.says.deepThought.2',
  'nimbo.says.deepThought.3',
];

/**
 * With the highest reasoning level chosen, Nimbo reads a book for as long as it stays chosen. The
 * first time the reader turns it up to that, it says so.
 */
export function useDeepThought(reasoning: NimboReasoning | undefined): NimboReaction | null {
  const deepest = reasoning ? isDeepest(reasoning) : false;
  /** The levels were known already, so this is the reader's choice and not the page arriving. */
  const known = Boolean(reasoning?.offer);
  const before = useRef({ deepest, known });
  const [moment, fire] = useNimboMoment();
  const [line] = useState(() => LINES[Math.floor(Math.random() * LINES.length)]!);
  useEffect(() => {
    const was = before.current;
    before.current = { deepest, known };
    if (deepest && !was.deepest && was.known) {
      fire({ id: 'reasoning.deepest.said', says: line, wears: 'book', priority: BAND.AMBIENT + 1 });
    }
  }, [deepest, known, fire, line]);
  if (!deepest) return null;
  return moment ?? READS;
}
