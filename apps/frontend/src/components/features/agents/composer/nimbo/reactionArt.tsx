import type { NimboExtras, NimboMood, ReactionMood } from './NimboArt';
import { NIMBO_PROPS } from './props';
import { ReactionFace, ReactionMarks, reacts } from './ReactionFaces';

/** Its curl stands taller when it is amazed and droops when it is sad. */
const CURLS: Partial<Record<ReactionMood, string>> = {
  amazed: 'M62 25q-2 -10 0 -16q2 -7 8 -6q6 1 5 7q-1 4 -6 2',
  sad: 'M62 25q-1 -8 7 -8q9 0 11 7q1 4 -3 5',
};

/**
 * What a reaction adds to Nimbo's picture: the face of its `mood`, and what it `wears` by its
 * name in `props/`, or by several names joined with `+`. Not part of the first load, so
 * `NimboArt` is handed this and does not ask.
 */
export function reactionArt(mood?: NimboMood, wears?: string): NimboExtras | undefined {
  // More than one where it keeps a hat on with the rest (`keepsOn` in `reactions.ts`).
  const worn = (wears?.split('+') ?? []).flatMap((name) => {
    const prop = Object.hasOwn(NIMBO_PROPS, name) ? NIMBO_PROPS[name] : undefined;
    return prop ? [{ name, ...prop }] : [];
  });
  const felt = mood && reacts(mood) ? mood : undefined;
  if (!felt && worn.length === 0) return undefined;
  const parts = (side: 'behind' | 'front') => {
    const drawn = worn.flatMap(({ name, [side]: Part }) => (Part ? [<Part key={name} />] : []));
    return drawn.length > 0 ? drawn : undefined;
  };
  return {
    curl: felt && CURLS[felt],
    face: felt && <ReactionFace mood={felt} />,
    marks: felt && <ReactionMarks mood={felt} />,
    behind: parts('behind'),
    front: parts('front'),
  };
}
