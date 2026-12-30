import toast from 'react-hot-toast';

let last = '';
let count = 0;

/**
 * The id for a message on how a save went, which takes the place of the one before it. Each has its
 * own: a message that is leaving takes along another of its id that comes just then.
 */
export function inPlaceOfLast(): string {
  toast.remove(last);
  count += 1;
  last = `settings-saved-${count}`;
  return last;
}

/** Says what is wrong after a save that was made. It names something to do, so it stays longer. */
export const sayWithWarning = (warning: string) =>
  toast.error(warning, { id: inPlaceOfLast(), duration: 20_000 });
