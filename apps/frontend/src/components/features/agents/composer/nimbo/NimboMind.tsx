'use client';

import { useEffect, useMemo, useRef } from 'react';
import { isComposingText } from '@/lib/keyboardShortcuts';
import '@/lib/i18n/dictionaries/nimbo';
import type { NimboLook } from './Nimbo';
import { NimboLine } from './NimboLine';
import { reactionArt } from './reactionArt';
import { useNimboReactions } from './reactions';
import { useNimboSources, type NimboRoom } from './sources';
import { useNimboTalks } from './useNimboTalks';
import { useTricksKept } from './useTricksKept';
// Its tricks come with this file, so that they are there before the first poke (`useNimbo.ts`).
import './tricks';

/**
 * What Nimbo makes of the page around it: it tells `onLook` how that makes it look, and says its
 * lines. It comes after the page's first load, with every source and every word.
 */
export default function NimboMind({
  quiet,
  hushed = false,
  played,
  onLook,
  ...room
}: NimboRoom & {
  /** Its weather bubble is open, so it says nothing else. */
  quiet: boolean;
  /** It says only what informs or answers a choice the reader made. */
  hushed?: boolean;
  /** Counts the reader's pokes and pick-ups, each of which sends a line away. */
  played: number;
  onLook: (look: NimboLook) => void;
}) {
  const [talks] = useNimboTalks(room.account);
  const { feels, since, wears, wakeful, shows, line, dismiss, hold } = useNimboReactions(
    useNimboSources(room),
    {
      talks,
      hushed,
      quiet,
    },
  );
  useTricksKept(room.account, shows, line?.reaction.id);
  // Its faces come with this file, so it can look sad about a connection that has gone.
  const art = useMemo(() => reactionArt(feels, wears), [feels, wears]);
  useEffect(() => {
    onLook({ feels, since, wakeful, art });
  }, [onLook, feels, since, wakeful, art]);
  useEffect(() => () => onLook({}), [onLook]);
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
  return (
    <>
      {/* Here before any line, so that one put in it is read out. Only what informs is. */}
      <span aria-live="polite" className="sr-only">
        {line?.reaction.informs ? line.text : null}
      </span>
      {line ? <NimboLine line={line} onDismiss={dismiss} onHold={hold} /> : null}
    </>
  );
}
