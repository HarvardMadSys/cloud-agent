'use client';

import type { RefObject } from 'react';
import type { NimboReaction } from '../reactions';
import { useArrival } from './arrival';
import { useBackAfterAway } from './backAfterAway';
import { useCompanions } from './companions';
import { useDeepThought, type NimboReasoning } from './deepThought';
import { useFileCatch } from './fileCatch';
import { useLateNight } from './lateNight';
import { useNewYear } from './newYear';
import { useOfflineShown } from './offline';
import { useGoodNews } from './goodNews';
import { useLanding } from './landing';
import { useJuggling, useTasksEnded } from './ownTasks';
import { usePlayLines } from './playLines';
import { usePromptText } from './promptText';
import { useLoadShown } from './serviceLoad';
import { useStartFailed } from './startFailed';
import { useThemeChange } from './themeChange';
import { useTricksTold } from './tricksKept';

/** What a source may look at, on the page Nimbo sits on. */
export interface NimboRoom {
  account?: string;
  /** The box the reader writes the task in. */
  taskBox: RefObject<HTMLTextAreaElement>;
  /** The reasoning level chosen for the task. */
  reasoning?: NimboReasoning;
  /** A task is being started, from Run until it has started or failed. */
  starting?: boolean;
  /** It has just dropped onto its seat, with the models set up. */
  landed?: boolean;
}

/**
 * Everything Nimbo reacts to. One line for each source, which is a hook in a file of its own
 * here; the order does not matter (`reactions.ts`).
 */
export function useNimboSources(room: NimboRoom): (NimboReaction | null)[] {
  const starting = room.starting === true;
  return [
    useBackAfterAway(),
    ...usePromptText(room),
    useFileCatch(room),
    useCompanions(),
    useLoadShown(room.account !== undefined),
    useOfflineShown(),
    useStartFailed(starting),
    useGoodNews(room),
    useLanding(room.landed === true),
    useTasksEnded(room.account, starting),
    useJuggling(),
    usePlayLines(),
    useDeepThought(room.reasoning),
    useThemeChange(),
    useArrival(room),
    useLateNight(room),
    useNewYear(room),
    useTricksTold(room),
  ];
}
