import { useLayoutEffect, useRef, useState } from 'react';

import type { CloudLabAutoscalingSnapshot } from '@/lib/api/compute';

import type { PoolAnswer } from '../reads/servers';
import { stoppedByFailures } from './autoscalingWords';

/**
 * The place that says why auto-scaling has stopped. Once Try again has ended that, `box` keeps the
 * height it had as `room`, so that nothing moves under the pointer, and the focus goes from the
 * button that is gone to `said`, which says what auto-scaling does now.
 */
export function useAfterTryAgain(
  pool: CloudLabAutoscalingSnapshot | null,
  replace: (pool: PoolAnswer) => void,
) {
  const box = useRef<HTMLDivElement>(null);
  const said = useRef<HTMLParagraphElement>(null);
  const hadFocus = useRef(false);
  const [room, setRoom] = useState<number>();
  // The next stop has a height of its own.
  if (room !== undefined && pool && stoppedByFailures(pool)) setRoom(undefined);
  useLayoutEffect(() => {
    if (room !== undefined && hadFocus.current) said.current?.focus({ preventScroll: true });
    hadFocus.current = false;
  }, [room]);
  return {
    box,
    said,
    room,
    onPool: (next: PoolAnswer) => {
      if (box.current && !stoppedByFailures(next)) {
        hadFocus.current = box.current.contains(document.activeElement);
        setRoom(box.current.offsetHeight);
      }
      replace(next);
    },
  };
}
