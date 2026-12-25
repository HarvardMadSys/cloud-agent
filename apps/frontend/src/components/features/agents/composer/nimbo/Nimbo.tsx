'use client';

import { useT } from '@/components/providers';
import { NimboArt } from './NimboArt';
import { useNimbo, type NimboRole } from './useNimbo';

/**
 * Nimbo, to play with: on the edge of the task box, where it is out of the flow and moves nothing,
 * or `standing` in a page that has little else to show.
 */
export function Nimbo({ standing = false, ...role }: NimboRole & { standing?: boolean }) {
  const t = useT();
  const { button, figure, mood, handlers } = useNimbo(role);
  return (
    <button
      ref={button}
      type="button"
      aria-label={t('composer.nimbo')}
      data-mood={mood}
      className={standing ? 'ui-nimbo ui-nimbo-standing' : 'ui-nimbo'}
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
