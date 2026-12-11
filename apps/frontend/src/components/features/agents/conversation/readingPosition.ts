// Where a reader is and where a move lands: the arithmetic behind
// `useConversationScroll`, in pure functions so that what decides where a click
// lands, which mark is current and what holds still is testable without a
// browser. The boxes it works on come from `transcriptGeometry`.

import type { BlockBox, TurnBox } from './transcriptGeometry';

/** Distance between the turn's opening and the top of the reading area. */
export const TURN_SCROLL_OFFSET_PX = 24;
/** Reading line from the top of the visible area, capped so a tall window does not push it down. */
const READING_LINE_MAX_PX = 96;
const READING_LINE_FRACTION = 0.2;

/**
 * Where the reader is, in terms that survive a layout change.
 *
 * A row under the reading line is the precise answer; the turn that owns it is
 * kept beside the row so a row that disappears — an attempt switch, a folded
 * tool result — still falls back inside the turn the reader was reading.
 */
export interface ReadingAnchor {
  blockKey?: string;
  turnKey: string;
  /** Position of that turn in the transcript, for the clamped fallback. */
  turnIndex: number;
  /** The anchored element's top minus the scroll offset when it was captured. */
  offset: number;
}

/** What the reader can see besides the reading line. */
export interface ReadingView {
  /** Bottom of the visible area, in content coordinates. */
  bottom: number;
  /** The anchor the reader had before this one. */
  previous: ReadingAnchor | null;
}

type AnchorTurn = Pick<TurnBox, 'key' | 'top' | 'skipped'>;

/** Which attempt the transcript is showing, and for which turn. */
export interface AttemptSelection {
  jobId: string;
  /** Display number of the selected attempt; 0 means "every attempt". */
  attemptNo: number;
}

/**
 * Whether a change of attempt should hold the reader's position.
 *
 * Only the reader choosing an older run is a reading position. The selection
 * also moves on its own — a queued turn starts and gains its first attempt, a
 * retry arrives and becomes the live one — and that must not stop the newest
 * output from being followed, which is what counting every change did.
 */
export function shouldHoldReading(
  previous: AttemptSelection,
  next: AttemptSelection,
  /** Attempt the reader last asked for, or null if they never chose one. */
  chosenAttemptNo: number | null,
  /** Display number of the newest attempt; 0 when the turn has none yet. */
  liveAttemptNo: number,
): boolean {
  if (previous.jobId !== next.jobId) return false;
  if (previous.attemptNo === next.attemptNo) return false;
  // Not something the reader asked for: the turn moved on by itself.
  if (chosenAttemptNo !== next.attemptNo) return false;
  // Asking for the newest run is not settling on a fixed older one.
  return next.attemptNo !== 0 && next.attemptNo !== liveAttemptNo;
}

/** Clamp a desired scroll offset to what the container can actually reach. */
export function clampScrollTop(top: number, maxScroll: number): number {
  if (!Number.isFinite(top)) return 0;
  return Math.min(Math.max(top, 0), Math.max(0, maxScroll));
}

/** Maximum scroll offset of a container, never negative. */
export function maxScrollTop(scrollHeight: number, clientHeight: number): number {
  return Math.max(0, scrollHeight - clientHeight);
}

/** Where a click on a turn's mark should land. */
export function turnScrollTop(anchorTop: number, maxScroll: number): number {
  return clampScrollTop(anchorTop - TURN_SCROLL_OFFSET_PX, maxScroll);
}

/** Where the reading line sits, in content coordinates, for a given scroll offset. */
export function readingLine(scrollTop: number, readingHeight: number): number {
  return scrollTop + Math.min(READING_LINE_MAX_PX, READING_LINE_FRACTION * readingHeight);
}

/**
 * The turn the reader is on.
 *
 * The last turn that starts at or above the reading line, so a long turn stays
 * current after its own question has scrolled off the top. At the end of the
 * transcript the newest turn wins outright: short content that cannot be
 * scrolled far enough to line up would otherwise leave an older mark lit.
 */
export function activeTurnKey(
  turns: readonly Pick<TurnBox, 'key' | 'top'>[],
  line: number,
  atEnd: boolean,
): string | null {
  if (turns.length === 0) return null;
  if (atEnd) return turns[turns.length - 1].key;
  let active = turns[0].key;
  for (const turn of turns) {
    if (turn.top > line) break;
    active = turn.key;
  }
  return active;
}

/** An anchor on `row`, or on the opening of turn `turnIndex` when there is no row. */
function anchorOn(
  turns: readonly AnchorTurn[],
  turnIndex: number,
  row: BlockBox | null,
  scrollTop: number,
): ReadingAnchor {
  const anchored = row?.top ?? turns[turnIndex].top;
  return {
    ...(row === null ? {} : { blockKey: row.key }),
    turnKey: turns[turnIndex].key,
    turnIndex,
    offset: anchored - scrollTop,
  };
}

/** Where an anchor is now, or null when its row was not read. */
function anchorTop(
  anchor: ReadingAnchor,
  turns: readonly AnchorTurn[],
  blocks: readonly BlockBox[],
): number | null {
  if (anchor.blockKey !== undefined) {
    return blocks.find((block) => block.key === anchor.blockKey)?.top ?? null;
  }
  return turns.find((turn) => turn.key === anchor.turnKey)?.top ?? null;
}

/**
 * The anchor when the reading line falls in a stored turn the browser has not
 * laid out: blank on screen, and about to take its real size, which moves
 * everything below it. What the reader does see stays put: the anchor they
 * already had while it is on screen (a jump's target), else the first laid-out
 * turn below the line on screen (what find in page revealed), else the opening
 * of the turn itself.
 */
function skippedTurnAnchor(
  turns: readonly AnchorTurn[],
  blocks: readonly BlockBox[],
  turnIndex: number,
  scrollTop: number,
  { bottom, previous }: ReadingView,
): ReadingAnchor {
  const kept = previous === null ? null : anchorTop(previous, turns, blocks);
  if (previous !== null && kept !== null && kept >= scrollTop && kept < bottom) {
    return { ...previous, offset: kept - scrollTop };
  }
  for (let index = turnIndex + 1; index < turns.length && turns[index].top < bottom; index += 1) {
    if (!turns[index].skipped) return anchorOn(turns, index, null, scrollTop);
  }
  return anchorOn(turns, turnIndex, null, scrollTop);
}

/**
 * The anchor a layout change should restore, or null when nothing is anchored.
 *
 * The row is the last one at or above the reading line within the turn under
 * it, never a row of an earlier turn: a stored turn between the two can still
 * take its real size and move one without the other.
 */
export function readingAnchorOf(
  turns: readonly AnchorTurn[],
  blocks: readonly BlockBox[],
  scrollTop: number,
  line: number,
  view: ReadingView = { bottom: Number.POSITIVE_INFINITY, previous: null },
): ReadingAnchor | null {
  if (turns.length === 0) return null;
  let turnIndex = 0;
  for (let index = 0; index < turns.length; index += 1) {
    if (turns[index].top > line) break;
    turnIndex = index;
  }
  if (turns[turnIndex].skipped) return skippedTurnAnchor(turns, blocks, turnIndex, scrollTop, view);
  const turnTop = turns[turnIndex].top;
  let row: BlockBox | null = null;
  for (const block of blocks) {
    // Read only to restore an anchor in a turn the browser skips; its rows'
    // places are not where the reader sees anything.
    if (block.skipped) continue;
    if (block.top > line) break;
    if (block.top >= turnTop) row = block;
  }
  return anchorOn(turns, turnIndex, row, scrollTop);
}

/**
 * The scroll offset that puts a reading anchor back where it was.
 *
 * A missing row falls back to the opening of the turn it belonged to, and a
 * missing turn to the nearest one still on the page — a definite landing spot,
 * never the end of the transcript.
 */
export function restoreScrollTop(
  anchor: ReadingAnchor,
  turns: readonly Pick<TurnBox, 'key' | 'top'>[],
  blocks: readonly BlockBox[],
  maxScroll: number,
): number | null {
  if (turns.length === 0) return null;
  if (anchor.blockKey !== undefined) {
    const row = blocks.find((block) => block.key === anchor.blockKey);
    if (row !== undefined) return clampScrollTop(row.top - anchor.offset, maxScroll);
  }
  const turn = turns.find((candidate) => candidate.key === anchor.turnKey);
  if (turn !== undefined) {
    // When no row was available, the turn itself was the original anchor.
    // Preserve its offset instead of treating it as a missing-row fallback.
    if (anchor.blockKey === undefined) return clampScrollTop(turn.top - anchor.offset, maxScroll);
    return turnScrollTop(turn.top, maxScroll);
  }
  const nearest = turns[Math.min(anchor.turnIndex, turns.length - 1)];
  return turnScrollTop(nearest.top, maxScroll);
}

/** Where output can still arrive, and how much of the page lies from its opening down. */
export interface LiveEnd {
  turnKey: string;
  height: number;
}

/**
 * The live end of a page `scrollHeight` tall, or null without turns: the
 * newest stored turn and the turn after it. That stored turn can still be
 * running behind a queued one, and `JobTranscript` always lays it out. Every
 * older stored turn is finished, so its size changes only when it takes its
 * real size as the reader nears it.
 */
export function liveEndOf(
  turns: readonly Pick<TurnBox, 'key' | 'top'>[],
  scrollHeight: number,
): LiveEnd | null {
  const from = turns.at(-2) ?? turns.at(-1);
  return from === undefined ? null : { turnKey: from.key, height: scrollHeight - from.top };
}

/**
 * Whether output the reader has not seen arrived between two measurements of
 * the live end: it grew, or a newer turn began. A stored turn that takes its
 * real size as the reader nears it grows the page too, but above the live end.
 * Without both measurements, any growth counts.
 */
export function grewAtLiveEnd(before: LiveEnd | null, after: LiveEnd | null): boolean {
  if (before === null || after === null || before.turnKey !== after.turnKey) return true;
  return after.height > before.height + 1;
}
