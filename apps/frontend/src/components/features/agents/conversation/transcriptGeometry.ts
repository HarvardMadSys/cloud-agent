// Where the Chat transcript's turns and rows are, read from the page.
//
// This is the expensive half of keeping a reader in place: a layout query per
// row. `useConversationScroll` decides when an answer is worth that and which
// rows it needs; this module only does the reading.
//
// A stored turn far from the reader is not laid out (`content-visibility: auto`,
// see `JobTranscript`). Its box reports the size the browser holds for it, but
// asking where a row inside it is lays the whole turn out, and the row's place
// is then one the reader does not see. So rows are read only in turns the
// browser has laid out, near the view, and in a turn asked for by name.

import { glideShift } from '@/lib/glide';

/** One turn's anchor, in the scroll container's content coordinates. */
export interface TurnBox {
  key: string;
  top: number;
  element: HTMLElement;
  /** The browser is skipping its contents. */
  skipped?: boolean;
}

/** One rendered row's anchor, in the scroll container's content coordinates. */
export interface BlockBox {
  key: string;
  top: number;
  /** Read in a turn the browser skips, to find an anchor that was there; not on screen. */
  skipped?: boolean;
}

/** Which turns have their rows read: those overlapping a span of the content, and one by name. */
interface RowSpan {
  /** The span's top and bottom, in content coordinates. */
  top: number;
  bottom: number;
  /** A turn whose rows are read wherever it is, such as the one a reading anchor names. */
  turnKey?: string;
}

/** How far beyond the visible area rows are read, in viewport heights. */
const ROW_SPAN_VIEWPORTS = 1;

/**
 * The span of content whose turns have their rows read for a view at
 * `scrollTop`: the visible area and a viewport above and below it, so the
 * reader can scroll a viewport either way before rows are read again.
 */
export function rowSpanAround(
  scrollTop: number,
  viewportHeight: number,
): { top: number; bottom: number } {
  const margin = ROW_SPAN_VIEWPORTS * viewportHeight;
  return { top: scrollTop - margin, bottom: scrollTop + viewportHeight + margin };
}

/** Whether rows read for `span` hold every row a view at `scrollTop` can be anchored on. */
export function rowsCoverView(
  span: { top: number; bottom: number },
  scrollTop: number,
  viewportHeight: number,
): boolean {
  return scrollTop >= span.top && scrollTop + viewportHeight <= span.bottom;
}

/** Whether the browser is skipping a turn's contents because it is far from the view. */
function isSkipped(turn: HTMLElement): boolean {
  // The turn's own box is still rendered; its contents are what is skipped. Its
  // first child (the prompt, a message or the activity list) always has a box,
  // so it fails this check only while skipped. Asked without the option, the
  // browser would compute the skipped turn's styles to answer.
  const first = turn.firstElementChild;
  return first !== null && first.checkVisibility?.({ contentVisibilityAuto: true }) === false;
}

/**
 * Every turn, and the rows a reader can see in the turns `span` selects, in
 * document order. Every row is inside a turn, so reading turn by turn keeps it.
 */
export function measureTranscript(
  container: HTMLElement,
  span: RowSpan,
): { turns: TurnBox[]; blocks: BlockBox[]; rowTurns: Set<string> } {
  // Content coordinate = viewport coordinate - origin.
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
 * Whether a turn that `turns` measured as skipped now takes a different size
 * and reaches into what `container` shows: its distance to the next turn
 * changed. A skipped turn holds its size until the browser lays it out, so
 * this is a turn laid out since, in view. Not one that holds focus out of
 * view: focus keeps a turn laid out, so it moved there since, and laid the
 * turn out without scrolling to it. Reads the turns' own boxes and the
 * container's, and the focused element's in such a turn.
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

/** Whether the focused element is inside `turn` but out of `view`. */
function focusOutOfView(turn: HTMLElement, view: DOMRect): boolean {
  const focused = turn.ownerDocument.activeElement;
  if (focused === null || !turn.contains(focused)) return false;
  const box = focused.getBoundingClientRect();
  return box.bottom <= view.top || box.top >= view.bottom;
}

/**
 * Whether a move `up` px while the composer got `shrink` px shorter is the browser
 * clamping the offset of a page that got shorter under the end: at least 1 px up,
 * and at most 1 px more than a composer shrink of at least 1 px.
 */
export function composerClamp(up: number, shrink: number): boolean {
  return shrink >= 1 && up >= 1 && up <= shrink + 1;
}

/**
 * How much of what `container` shows the sticky `composer` covers. Only the
 * part that floats over the visible band hides content; on short pages the
 * composer sits in the flow and hides nothing.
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
