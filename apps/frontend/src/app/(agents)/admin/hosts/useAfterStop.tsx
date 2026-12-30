import { useRef, useState } from 'react';

import type { CloudLabAutoscalingSnapshot } from '@/lib/api/compute';
import { AroundChange } from '@/lib/aroundChange';
import { glideAround } from '@/lib/glide';
import { useMountedRef } from '@/lib/useMountedRef';

import { stoppedByFailures } from './autoscalingWords';

/** The most that systems leave between the two presses of a double click. */
const DOUBLE_CLICK_MS = 500;
const PRESSES = ['pointerdown', 'mousedown', 'click'] as const;

/** The second press of a double click does nothing to what has come up under the first. */
function ignorePressesIn({ left, right, top, bottom }: DOMRect) {
  const ignore = (event: MouseEvent) => {
    const { clientX: x, clientY: y } = event;
    if (x <= left || x >= right || y <= top || y >= bottom) return;
    // A key presses what has the focus, wherever that is.
    if (event.type === 'click' && event.detail === 0) return;
    event.preventDefault();
    event.stopPropagation();
  };
  for (const press of PRESSES) window.addEventListener(press, ignore, true);
  setTimeout(() => {
    for (const press of PRESSES) window.removeEventListener(press, ignore, true);
  }, DOUBLE_CLICK_MS);
}

/**
 * The place, `box`, that says why auto-scaling has stopped. That can end by Try again, or by a read
 * while its request is still out. Either way what is under the place closes up, and the focus goes
 * from the button that is gone to `said`, which says what auto-scaling does now.
 */
export function useAfterStop(pool: CloudLabAutoscalingSnapshot | null) {
  const box = useRef<HTMLDivElement>(null);
  const said = useRef<HTMLParagraphElement>(null);
  const open = useMountedRef();
  const stopped = pool !== null && stoppedByFailures(pool);
  const [hadStopped, setHadStopped] = useState(stopped);
  if (stopped && !hadStopped) setHadStopped(true);

  const before = () => {
    const place = box.current;
    if (!place || stopped) return null;
    glideAround(place, { closing: [...place.children] });
    return { area: place.getBoundingClientRect(), had: place.contains(document.activeElement) };
  };
  const after = ({ area, had }: NonNullable<ReturnType<typeof before>>) => {
    if (had) said.current?.focus({ preventScroll: true });
    ignorePressesIn(area);
  };
  return {
    box,
    said,
    /** Whether the page or the drawer with the place is still there. */
    open,
    /** Whether it had stopped at any time since that was opened. */
    hadStopped,
    /** Goes after the place: what is new in that is there by then, and can take the focus. */
    change: <AroundChange on={stopped} before={before} after={after} />,
  };
}
