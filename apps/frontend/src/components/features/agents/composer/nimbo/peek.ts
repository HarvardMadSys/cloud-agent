import { scrollerOf } from '@/lib/geometry';
import { motionAllowed, UI_DURATION_GENTLE_MS, UI_SPRING_SMOOTH } from '@/lib/motion';

/** This much of it is behind the panel's edge: its feet, and nothing of its face. */
const BEHIND = 0.19;
/** Between it and the end of the panel's edge, which is round. */
const FROM_CORNER_PX = 20;
/** How far its eyes turn, in the units of its drawing (`LOOK` in `useNimbo.ts`). */
const LOOK = 3;

/** Resolves once it is back on its seat, or has set off again. */
let home: Promise<void> = Promise.resolve();
export const backHome = () => home;

const seated = () => document.querySelector<HTMLElement>('button.ui-nimbo:not(.ui-nimbo-standing)');

/** Turns its eyes to the middle of `target`. The pointer takes them over as it moves. */
function lookAt(nimbo: HTMLElement, target: DOMRect) {
  const own = nimbo.getBoundingClientRect();
  const x = target.left + target.width / 2 - (own.left + own.width / 2);
  const y = target.top + target.height / 2 - (own.top + own.height / 2);
  const far = Math.max(60, Math.hypot(x, y));
  const turn = `translate(${(x / far) * LOOK}px, ${(y / far) * LOOK}px)`;
  nimbo.style.setProperty('--ui-nimbo-look', turn);
}

/**
 * How far from its seat it looks over the top edge of `panel`, or null where that place is not
 * in view.
 */
function perch(nimbo: HTMLElement, panel: HTMLElement): { x: number; y: number } | null {
  const box = nimbo.offsetParent;
  if (!box) return null;
  // Of its layout, which no movement changes: it may be on its way back, or in flight.
  const { left: x, top: y } = box.getBoundingClientRect();
  const seat = new DOMRect(
    x + box.clientLeft + nimbo.offsetLeft,
    y + box.clientTop + nimbo.offsetTop,
    nimbo.offsetWidth,
    nimbo.offsetHeight,
  );
  const edge = panel.getBoundingClientRect();
  const left = Math.min(seat.left, edge.right - FROM_CORNER_PX - seat.width);
  const top = edge.top - seat.height * (1 - BEHIND);
  const pane = scrollerOf(nimbo)?.getBoundingClientRect();
  if (top < Math.max(0, pane?.top ?? 0) || left < edge.left) return null;
  return { x: left - seat.left, y: top - seat.top };
}

/**
 * Nimbo leaves its seat and looks over the top edge of `panel`, which is in front of it, so it
 * covers nothing there. Its eyes follow the pointer, or else the choice that has the focus. It
 * drifts back when the returned function is called. With reduced motion it looks from its seat.
 *
 * Its way is in `translate`: `transform` is that of its play (`play.ts`). Away it is no toy, and
 * says nothing (`offSeat` in `reactions.ts`).
 */
export function peekOver(panel: HTMLElement): () => void {
  const nimbo = seated();
  if (!nimbo) return () => {};
  let over = false;
  let way: Animation | undefined;
  const travel = (to: string) => {
    const from = getComputedStyle(nimbo).translate;
    way?.cancel();
    nimbo.style.translate = to;
    way = nimbo.animate([{ translate: from }, { translate: to || 'none' }], {
      duration: UI_DURATION_GENTLE_MS,
      easing: UI_SPRING_SMOOTH,
    });
    return way.finished.then(
      () => {},
      () => {},
    );
  };
  const place = () => {
    const spot = perch(nimbo, panel);
    return spot ? `${Math.round(spot.x)}px ${Math.round(spot.y)}px` : null;
  };
  const go = () => {
    if (over) return;
    const focused = panel.contains(document.activeElement) ? document.activeElement : null;
    const spot = motionAllowed(nimbo) && nimbo.dataset.mood !== 'held' ? place() : null;
    if (!spot) {
      lookAt(nimbo, panel.getBoundingClientRect());
      return;
    }
    nimbo.setAttribute('data-away', '');
    void travel(spot).then(() => {
      if (!over) lookAt(nimbo, (focused?.closest('label') ?? panel).getBoundingClientRect());
    });
  };
  // The panel is not where it will be until its entrance has ended.
  void Promise.allSettled((panel.getAnimations?.() ?? []).map((each) => each.finished)).then(go);

  const focused = ({ target }: FocusEvent) => {
    const choice = target instanceof Element ? target.closest('label') : null;
    if (choice) lookAt(nimbo, choice.getBoundingClientRect());
  };
  // The panel is placed by its style, anew as the page around it moves or the window changes.
  const follow = new MutationObserver(() => {
    const spot = place() ?? '';
    if (!nimbo.hasAttribute('data-away') || spot === nimbo.style.translate) return;
    way?.cancel();
    nimbo.style.translate = spot;
  });
  follow.observe(panel, { attributes: true, attributeFilter: ['style'] });
  panel.addEventListener('focusin', focused);
  return () => {
    over = true;
    panel.removeEventListener('focusin', focused);
    follow.disconnect();
    nimbo.style.removeProperty('--ui-nimbo-look');
    if (!nimbo.hasAttribute('data-away')) return;
    const back = travel('');
    const mine = way;
    home = back.then(() => {
      // Set off again meanwhile, it is still away.
      if (mine === way && !nimbo.style.translate) nimbo.removeAttribute('data-away');
    });
  };
}
