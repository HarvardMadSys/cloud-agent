'use client';

import { Component, useRef, type HTMLAttributes, type ReactNode, type RefObject } from 'react';
import { arriveInOrder, glideAround, drawn } from '@/lib/glide';
import { fadeAllowed, motionAllowed, UI_DURATION_FAST_MS, UI_EASE } from '@/lib/motion';

/**
 * Motion for a section that opens in place under its row: a model's details,
 * a server's, a form behind an Add button. What the section displaces slides
 * to its new place, and the section fades in as it opens and out as it closes.
 *
 * `Disclosing` is the element that holds the section, and stays while the
 * section comes and goes. The section itself is marked `data-disclosure-body`,
 * whether it is mounted as it opens or only hidden before; it may be several
 * rows, each marked.
 */
const HOLDER = 'data-disclosure';
const BODY = '[data-disclosure-body]';

/**
 * What is open in `holder`, leaving out what a holder inside it has open and
 * the copy of a section that is fading out.
 */
function openBodies(holder: Element): HTMLElement[] {
  return [...holder.querySelectorAll<HTMLElement>(BODY)].filter(
    (body) =>
      body.parentElement?.closest(`[${HOLDER}]`) === holder &&
      !body.closest('[data-exit-ghost]') &&
      drawn(body),
  );
}

function arrive(bodies: HTMLElement[]) {
  arriveInOrder(bodies);
  for (const body of bodies) {
    // With reduced motion a section still fades in, without moving.
    if (motionAllowed(body) || !fadeAllowed(body)) continue;
    body.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: UI_DURATION_FAST_MS,
      easing: UI_EASE,
    });
  }
}

/**
 * Notes how `holder` is drawn just before its section opens or closes, and moves from there. For a
 * change that is not React's, such as the browser's own toggle of a `<details>`.
 */
export function glideDisclosure(holder: HTMLElement) {
  if (typeof ResizeObserver === 'undefined') return;
  const closing = openBodies(holder);
  glideAround(holder, { closing });
  // Answers once the page is laid out with the change and before it is
  // painted, after the observer `glideAround` made.
  const observer = new ResizeObserver(() => {
    observer.disconnect();
    const open = openBodies(holder);
    // Read by `.ui-rows`, whose rows start below its edge as a section closes.
    holder.setAttribute(HOLDER, closing.length > open.length ? 'closing' : '');
    arrive(open.filter((body) => !closing.includes(body)));
  });
  observer.observe(holder);
}

/**
 * React gives a class, and only a class, a look at the page before a commit
 * changes it, so a section moves whatever opened or closed it: a press, a
 * saved form, an answer that takes it away. One that is open as the page is
 * drawn is simply there.
 */
class Watch extends Component<{ open: boolean; holder: RefObject<HTMLElement> }> {
  getSnapshotBeforeUpdate(previous: { open: boolean }): null {
    const holder = this.props.holder.current;
    if (previous.open !== this.props.open && holder) glideDisclosure(holder);
    return null;
  }

  // React asks for this beside `getSnapshotBeforeUpdate`; the motion starts itself.
  componentDidUpdate(): void {}

  render(): ReactNode {
    return null;
  }
}

type Tag = 'div' | 'li' | 'section' | 'details';

export function Disclosing({
  as = 'div',
  open,
  children,
  ...rest
}: { as?: Tag; open?: boolean; children?: ReactNode } & HTMLAttributes<HTMLElement>) {
  const holder = useRef<HTMLElement>(null);
  // The tags take the same props; the type of `ref` alone tells them apart.
  const Holder = as as 'section';
  return (
    <Holder ref={holder} {...rest} {...{ [HOLDER]: '' }} {...(as === 'details' ? { open } : {})}>
      <Watch open={open ?? false} holder={holder} />
      {children}
    </Holder>
  );
}

/**
 * The place of a section that a control elsewhere opens, such as a form under
 * the page's Add button: empty and without height until it has something.
 */
export function DisclosingSlot({ children }: { children: ReactNode }) {
  const open = Boolean(children);
  return (
    <Disclosing open={open}>
      {open ? <div data-disclosure-body="">{children}</div> : null}
    </Disclosing>
  );
}
