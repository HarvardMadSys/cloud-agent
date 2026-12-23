import { Component, type RefObject } from 'react';
import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_FAST_MS,
  UI_DURATION_SNAPPY_MS,
  UI_EASE,
  UI_SPRING_SNAPPY,
} from '@/lib/motion';

const BAR = 'data-active-row-bar';

/** Marks what scrolls the rows, where that is not a `nav`. */
export const ROW_VIEW = { 'data-active-row-view': '' };

/**
 * The short crimson bar at the leading edge of the open task's row, of Archived,
 * or of the current page's in the settings and admin menus. It is part of that
 * row, so it goes wherever the row goes: pinned, moved up by an archive, faded
 * with its project, scrolled. `ActiveRowSlide` draws it coming from the row that was
 * open before.
 */
export function ActiveRowBar() {
  return (
    <span
      {...{ [BAR]: '' }}
      aria-hidden="true"
      // Over the rows it passes, which come later in the page.
      className="pointer-events-none absolute inset-y-2 left-0 z-[1] w-0.5 origin-top rounded-full bg-accent"
    />
  );
}

/** The bar as drawn now, on its way from another row or not. */
function drawnBar(list: HTMLElement | null): HTMLElement | null {
  const bars = list?.querySelectorAll<HTMLElement>(`[${BAR}]`) ?? [];
  return [...bars].find((bar) => !bar.closest('[data-exit-ghost]')) ?? null;
}

/** Where a bar was drawn. */
interface Place {
  top: number;
  height: number;
}

/**
 * `place` as seen in what `bar`'s row scrolls in: a row out of view is at the edge it left by. That
 * is the `nav` or `ROW_VIEW`; the row at the foot is outside it, and does not scroll. The lower
 * edge is a bar's height inside, since below it the bar would give rows that fit something to
 * scroll.
 */
function inView(place: Place, bar: HTMLElement, list: HTMLElement): Place {
  const view = (bar.closest('nav, [data-active-row-view]') ?? list).getBoundingClientRect();
  const lowest = view.bottom - place.height;
  const top = Math.max(view.top - place.height, Math.min(place.top, lowest));
  return { top, height: place.height };
}

function slideFrom(list: HTMLElement, from: Place) {
  const bar = drawnBar(list);
  if (!bar) return;
  if (!motionAllowed(bar)) {
    if (!fadeAllowed(bar)) return;
    bar.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: UI_DURATION_FAST_MS,
      easing: UI_EASE,
    });
    return;
  }
  const to = bar.getBoundingClientRect();
  if (!from.height || !to.height) return;
  const { top } = inView(from, bar, list);
  bar.animate(
    [
      { transform: `translateY(${top - to.top}px) scaleY(${from.height / to.height})` },
      { transform: 'translateY(0) scaleY(1)' },
    ],
    { duration: UI_DURATION_SNAPPY_MS, easing: UI_SPRING_SNAPPY },
  );
}

interface ActiveRowSlideProps {
  /** The key of the open task's row, or of the current page's. */
  on: string | null;
  list: RefObject<HTMLElement | null>;
}

/**
 * Slides the bar from the row that was open to the one that is. Where the bar
 * was not drawn before, or is not drawn after (its row has not loaded, or its
 * project is closed), it is simply where it is. React gives only a class a
 * look at the page before a commit changes it, which is where the bar, still
 * sliding or not, is found.
 */
export class ActiveRowSlide extends Component<ActiveRowSlideProps> {
  getSnapshotBeforeUpdate(previous: ActiveRowSlideProps): Place | null {
    const list = this.props.list.current;
    if (!list || previous.on === this.props.on) return null;
    const bar = drawnBar(list);
    return bar && inView(bar.getBoundingClientRect(), bar, list);
  }

  componentDidUpdate(_props: ActiveRowSlideProps, _state: unknown, from: Place | null): void {
    const list = this.props.list.current;
    // After the rows themselves have been set moving (`useFlipRows`, whose
    // observer answers first), so the bar starts from where it was on screen.
    if (from && list) queueMicrotask(() => slideFrom(list, from));
  }

  render() {
    return null;
  }
}
