'use client';

import type { RefObject } from 'react';
import { useT } from '@/components/providers';
import { NimboArt } from './NimboArt';
import { useNimbo } from './useNimbo';

/** Nimbo on the edge of the task box, to play with. It is out of the flow and moves nothing. */
export function Nimbo({
  taskBox,
  cheering,
}: {
  taskBox: RefObject<HTMLTextAreaElement>;
  /** A task is being started. */
  cheering: boolean;
}) {
  const t = useT();
  const { button, figure, mood, handlers } = useNimbo(taskBox, cheering);
  return (
    <button
      ref={button}
      type="button"
      aria-label={t('composer.nimbo')}
      data-mood={mood}
      className="ui-nimbo"
      {...handlers}
    >
      <span ref={figure} className="block h-full w-full origin-bottom">
        <NimboArt mood={mood} />
      </span>
    </button>
  );
}

/** Nimbo in the server's HTML, in the same seat, before the app can run. */
export function NimboSeated() {
  return (
    <span aria-hidden="true" data-mood="calm" className="ui-nimbo pointer-events-none">
      <NimboArt />
    </span>
  );
}
