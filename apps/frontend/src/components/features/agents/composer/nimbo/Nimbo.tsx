'use client';

import { forwardRef, useImperativeHandle, type ForwardedRef } from 'react';
import { useT } from '@/components/providers';
import { NimboArt, type NimboExtras } from './NimboArt';
import type { NimboWeather } from './NimboWeather';
import { useNimbo, type NimboRole } from './useNimbo';

/**
 * Nimbo, to play with: on the edge of the task box, where it is out of the flow and moves nothing,
 * or `standing` in a page that has little else to show.
 */
export const Nimbo = forwardRef(NimboImpl);

function NimboImpl(
  {
    standing = false,
    weather: outside,
    talks,
    art,
    ...role
  }: NimboRole & {
    standing?: boolean;
    weather?: NimboWeather;
    /** What the reaction it `feels` adds to its picture, and what it wears. */
    art?: NimboExtras;
    /** Whether what it says is open, where a poke opens that. */
    talks?: boolean;
  },
  ref: ForwardedRef<HTMLButtonElement>,
) {
  const t = useT();
  const { button, figure, faces, mood, handlers } = useNimbo(role);
  useImperativeHandle(ref, () => button.current!, [button]);
  // The rain and the rainbow of its own making take the sky over.
  const weather = mood === 'stormy' || mood === 'rainbow' ? undefined : outside;
  // In play it has the face of its play, and keeps on what it wears.
  const extras =
    mood === role.feels ? art : { ...faces.current[mood], behind: art?.behind, front: art?.front };
  return (
    <button
      ref={button}
      type="button"
      aria-label={t('composer.nimbo')}
      aria-expanded={talks}
      data-mood={mood}
      data-sky={weather?.sky}
      className={standing ? 'ui-nimbo ui-nimbo-standing' : 'ui-nimbo'}
      {...handlers}
    >
      <span ref={figure} className="block h-full w-full origin-bottom">
        <NimboArt mood={mood} weather={weather} extras={extras} />
      </span>
    </button>
  );
}

/** How a reaction makes it look. */
export type NimboLook = Pick<NimboRole, 'feels' | 'since' | 'wakeful'> & { art?: NimboExtras };

/** Nimbo in the server's HTML, in the same seat, before the app can run. */
export function NimboSeated() {
  return (
    <span aria-hidden="true" data-mood="calm" className="ui-nimbo pointer-events-none">
      <NimboArt />
    </span>
  );
}
