import { startTransition, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import type { ConversationTurnDescription } from '../conversation/conversationTurnNavigation';
import { isSuccessfulState } from '../conversationJob';

/** How long after the conversation the first turn left for later is drawn, and each next one. */
const FIRST_MS = 50;
const NEXT_MS = 16;

/**
 * At least how many rows a text takes. A line of it counts as one row at most, since a line of
 * code or of a table does not wrap, and as less when short, since those of a paragraph join.
 */
function leastRows(text: string): number {
  return text.split('\n').reduce((rows, line) => rows + Math.min(1, line.length / 120), 0);
}

/**
 * At least how tall a turn is: room for a prompt and a footer, and the texts every level of Chat
 * draws in full. Those are what the reader wrote and the answer, but no message before the answer,
 * which Compact folds, and not the instruction of a goal's round, which is closed.
 */
function leastHeight(turn: ConversationTurnDescription): number {
  const texts = turn.goalTurn
    ? []
    : turn.messages.filter(({ role, midTurn }) => role === 'user' && !midTurn);
  let rows = 0;
  for (const { content } of texts) rows += leastRows(content);
  const answer = turn.events.findLast((event) => event.kind === 'message');
  if (answer?.kind === 'message' && isSuccessfulState(turn.state)) rows += leastRows(answer.text);
  return 80 + Math.floor(rows) * 20;
}

export type LaterTurns = ReadonlyMap<number, number>;

/**
 * The turns of a conversation shown from its end that can be drawn after the ones in view, by
 * number, and how long after: opening a long conversation then takes no longer than a short one.
 */
export function laterTurns(turns: readonly ConversationTurnDescription[]): LaterTurns {
  const later = new Map<number, number>();
  // The newest of these is not left out: the browser lays it out in any case.
  let room = window.innerHeight;
  for (let index = turns.length - 1; index >= 0; index -= 1) {
    if (room <= 0) later.set(turns[index].displayNo, FIRST_MS + later.size * NEXT_MS);
    room -= leastHeight(turns[index]);
  }
  return later;
}

/**
 * Whether a turn is drawn yet: at once without `ms`, and otherwise after that, in the time that
 * clicks and typing leave. One that comes near the view before then is drawn there and then, as
 * the browser does with a turn it skips.
 */
export function useDrawnLater(ms: number | undefined): {
  drawn: boolean;
  section: RefObject<HTMLElement>;
} {
  const section = useRef<HTMLElement>(null);
  const [drawn, setDrawn] = useState(ms === undefined);
  // Before the first paint, which is when the browser first says what it skips.
  useLayoutEffect(() => {
    const element = section.current;
    if (drawn || !element) return undefined;
    const timer = setTimeout(() => startTransition(() => setDrawn(true)), ms);
    const follow = (event: Event) => {
      if (event.target !== element) return;
      if (!(event as ContentVisibilityAutoStateChangeEvent).skipped) setDrawn(true);
    };
    element.addEventListener('contentvisibilityautostatechange', follow);
    return () => {
      clearTimeout(timer);
      element.removeEventListener('contentvisibilityautostatechange', follow);
    };
  }, [drawn, ms]);
  return { drawn, section };
}
