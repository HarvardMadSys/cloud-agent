'use client';

import type { RefObject } from 'react';
import type { NimboReaction } from '../reactions';
import { useBackAfterAway } from './backAfterAway';

/** What a source may look at, on the page Nimbo sits on. */
export interface NimboRoom {
  account?: string;
  /** The box the reader writes the task in. */
  taskBox: RefObject<HTMLTextAreaElement>;
}

/**
 * Everything Nimbo reacts to. One line for each source, which is a hook in a file of its own
 * here; the order does not matter (`reactions.ts`).
 */
// eslint-disable-next-line @typescript-eslint/no-unused-vars -- For the sources to come.
export function useNimboSources(room: NimboRoom): (NimboReaction | null)[] {
  return [useBackAfterAway()];
}
