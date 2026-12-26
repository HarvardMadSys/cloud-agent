'use client';

import type { RefObject } from 'react';
import type { NimboReaction } from '../reactions';
import { useBackAfterAway } from './backAfterAway';
import { useFileCatch } from './fileCatch';
import { useOfflineShown } from './offline';
import { useJuggling, useTasksEnded } from './ownTasks';
import { usePromptText } from './promptText';
import { useLoadShown } from './serviceLoad';
import { useStartFailed, useStarting } from './startFailed';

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
  const starting = useStarting();
  return [
    useBackAfterAway(),
    ...usePromptText(room),
    useFileCatch(room),
    useLoadShown(room.account !== undefined),
    useOfflineShown(),
    useStartFailed(starting),
    useTasksEnded(room.account, starting),
    useJuggling(),
  ];
}
