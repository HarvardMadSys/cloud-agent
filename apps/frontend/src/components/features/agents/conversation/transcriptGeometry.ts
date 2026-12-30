// Where the transcript's turns and rows are: a layout query per row, so `useConversationScroll`
// decides when one is worth it. A stored turn far from the reader is not laid out
// (`content-visibility: auto`, see `JobTranscript`), and asking where a row inside it is lays the
// whole turn out, so rows are read only near the view and in a turn asked for by name.

import { glideShift } from '@/lib/glide';

export interface TurnBox {
  key: string;
  top: number;
  element: HTMLElement;
  /** The browser is skipping its contents. */
  skipped?: boolean;
}

export interface BlockBox {
  key: string;
  top: number;
  /** Read in a turn the browser skips, to find an anchor that was there; not on screen. */
  skipped?: boolean;
}

/** Which turns have their rows read: those overlapping a span of the content, and one by name. */
interface RowSpan {
  top: number;
  bottom: number;
  turnKey?: string;
}

/** How far beyond the visible area rows are read, in viewport heights. */
const ROW_SPAN_VIEWPORTS = 1;

export function rowSpanAround(
  scrollTop: number,
  viewportHeight: number,
): { top: number; bottom: number } {
  const margin = ROW_SPAN_VIEWPORTS * viewportHeight;
  return { top: scrollTop - margin, bottom: scrollTop + viewportHeight + margin };
}

export function rowsCoverView(
  span: { top: number; bottom: number },
  scrollTop: number,
  viewportHeight: number,
): boolean {
  return scrollTop >= span.top && scrollTop + viewportHeight <= span.bottom;
}

/** Whether the browser is skipping a turn's contents because it is far from the view. */
function isSkipped(turn: HTMLElement): boolean {
  // A turn's first child always has a box, so it fails this check only while skipped. Asked
  // without the option, the browser would compute the skipped turn's styles to answer.
  const first = turn.firstElementChild;
  return first !== null && first.checkVisibility?.({ contentVisibilityAuto: true }) === false;
}

/** Every turn, and the rows of the turns `span` selects, in document order. */
export function measureTranscript(
  container: HTMLElement,
  span: RowSpan,
): { turns: TurnBox[]; blocks: BlockBox[]; rowTurns: Set<string> } {
  const origin = container.getBoundingClientRect().top - container.scrollTop;
  const turns: TurnBox[] = [];
  const blocks: BlockBox[] = [];
  const rowTurns = new Set<string>();
  for (const element of container.querySelectorAll<HTMLElement>('[data-turn-key]')) {
    const key = element.dataset.turnKey;
    if (!key) continue;
    const box = element.getBoundingClientRect();
    // Where it is laid out: a row on its way there is not at its place yet.
    const top = box.top - glideShift(element) - origin;
    const named = key === span.turnKey;
    const skipped = isSkipped(element);
    turns.push({ key, top, element, skipped });
    if (!named && (skipped || top >= span.bottom || top + box.height <= span.top)) continue;
    rowTurns.add(key);
    for (const row of element.querySelectorAll<HTMLElement>('[data-block-key]')) {
      if (row.closest('[hidden]')) continue;
      const rowKey = row.dataset.blockKey;
      if (!rowKey) continue;
      const rowTop = row.getBoundingClientRect().top - glideShift(row) - origin;
      blocks.push(skipped ? { key: rowKey, top: rowTop, skipped } : { key: rowKey, top: rowTop });
    }
  }
  return { turns, blocks, rowTurns };
}

/**
 * Whether a turn measured as skipped has since been laid out and reaches into view: its distance
 * to the next turn changed. Not one that holds focus out of view, which lays a turn out without
 * scrolling to it.
 */
export function resizedSkippedTurn(turns: readonly TurnBox[], container: Element): boolean {
  let top: number | undefined; // The current top of `turns[index]`, once read.
  let view: DOMRect | undefined;
  for (let index = 0; index + 1 < turns.length; index += 1) {
    const turn = turns[index];
    const next = turns[index + 1];
    if (!turn.skipped || !turn.element.isConnected || !next.element.isConnected) {
      top = undefined;
      continue;
    }
    const turnTop = top ?? turn.element.getBoundingClientRect().top;
    top = next.element.getBoundingClientRect().top;
    if (Math.abs(top - turnTop - (next.top - turn.top)) < 1) continue;
    view ??= container.getBoundingClientRect();
    if (turnTop < view.bottom && top > view.top && !focusOutOfView(turn.element, view)) return true;
  }
  return false;
}

function focusOutOfView(turn: HTMLElement, view: DOMRect): boolean {
  const focused = turn.ownerDocument.activeElement;
  if (focused === null || !turn.contains(focused)) return false;
  const box = focused.getBoundingClientRect();
  return box.bottom <= view.top || box.top >= view.bottom;
}

/**
 * Whether a move `up` px while the composer got `shrink` px shorter is the browser clamping the
 * offset; 1 px of slack for rounding.
 */
export function composerClamp(up: number, shrink: number): boolean {
  return shrink >= 1 && up >= 1 && up <= shrink + 1;
}

/**
 * How much of what `container` shows the sticky `composer` covers; on short pages it sits in the
 * flow and hides nothing.
 */
export function composerOcclusion(container: Element, composer: Element | null): number {
  if (composer === null) return 0;
  const bounds = container.getBoundingClientRect();
  const composerBounds = composer.getBoundingClientRect();
  return Math.max(
    0,
    Math.min(bounds.bottom, composerBounds.bottom) - Math.max(bounds.top, composerBounds.top),
  );
}

/** Where the newest turn's answer starts, in content coordinates, or null where it has none. */
export function lastAnswerTop(container: HTMLElement): number | null {
  const turn = [...container.querySelectorAll('[data-turn-key]')].at(-1);
  const answer = turn && [...turn.querySelectorAll('[data-answer="final"]')].at(-1);
  if (!answer) return null;
  const { top } = answer.getBoundingClientRect();
  return top - container.getBoundingClientRect().top + container.scrollTop;
}
