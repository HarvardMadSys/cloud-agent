'use client';

import type { RefObject } from 'react';
import type { NimboReaction } from '../reactions';
import { useBackAfterAway } from './backAfterAway';
import { useFileCatch } from './fileCatch';
import { usePromptText } from './promptText';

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
export function useNimboSources(room: NimboRoom): (NimboReaction | null)[] {
  return [useBackAfterAway(), ...usePromptText(room), useFileCatch(room)];
}
