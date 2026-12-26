'use client';

import { useEffect, useRef, type RefObject } from 'react';
import { isComposingText } from '@/lib/keyboardShortcuts';
import '@/lib/i18n/dictionaries/nimbo';
import type { NimboLook } from './Nimbo';
import { NimboLine } from './NimboLine';
import { useNimboReactions } from './reactions';
import { useNimboSources, type NimboRoom } from './sources';
import { useNimboTalks } from './useNimboTalks';

/** Its other faces are fetched this long after its reactions have come. */
const FACES_AFTER_MS = 2_000;

/**
 * What Nimbo makes of the page around it: it tells `onLook` how that makes it look, and says its
 * lines. It comes after the page's first load, with every source and every word.
 */
export default function NimboMind({
  quiet,
  played,
  announcer,
  onLook,
  ...room
}: NimboRoom & {
  /** Its weather bubble is open, so it says nothing else. */
  quiet: boolean;
  /** Counts the reader's pokes and pick-ups, each of which sends a line away. */
  played: number;
  /** A live region of the page, for the lines that are read out. */
  announcer: RefObject<HTMLElement | null>;
  onLook: (look: NimboLook) => void;
}) {
  const [talks] = useNimboTalks(room.account);
  const { feels, since, wears, wakeful, line, dismiss, hold } = useNimboReactions(
    useNimboSources(room),
    {
      talks,
      quiet,
    },
  );
  useEffect(() => {
    onLook({ feels, since, wears, wakeful });
  }, [onLook, feels, since, wears, wakeful]);
  useEffect(() => () => onLook({}), [onLook]);
  // Its other faces are fetched while nothing else is, so that it can look sad about a
  // connection that has gone.
  useEffect(() => {
    const fetch = () => void import('./ReactionFaces').catch(() => undefined);
    const timer = window.setTimeout(fetch, FACES_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, []);
  const answered = useRef(played);
  useEffect(() => {
    if (answered.current !== played) dismiss();
    answered.current = played;
  }, [played, dismiss]);
  const said = line !== null;
  useEffect(() => {
    if (!said) return undefined;
    // Escape is not taken: an open menu has it first (`useTopLayerEscape`), and whatever else
    // listens for it still hears it.
    const pressed = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !isComposingText(event)) dismiss();
    };
    window.addEventListener('keydown', pressed);
    return () => window.removeEventListener('keydown', pressed);
  }, [said, dismiss]);
  if (!line) return null;
  return <NimboLine line={line} announcer={announcer} onDismiss={dismiss} onHold={hold} />;
}
