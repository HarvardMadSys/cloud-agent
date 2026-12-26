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
 * name in `props/`. Not part of the first load, so `NimboArt` is handed this and does not ask.
 */
export function reactionArt(mood?: NimboMood, wears?: string): NimboExtras | undefined {
  const prop = wears ? NIMBO_PROPS[wears] : undefined;
  const felt = mood && reacts(mood) ? mood : undefined;
  if (!felt && !prop) return undefined;
  return {
    curl: felt && CURLS[felt],
    face: felt && <ReactionFace mood={felt} />,
    marks: felt && <ReactionMarks mood={felt} />,
    behind: prop?.behind && <prop.behind />,
    front: prop?.front && <prop.front />,
  };
}
