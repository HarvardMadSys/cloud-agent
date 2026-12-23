import { standingUnder } from '@/lib/glide';

const CONTROL = 'a, button, summary';

/**
 * The control a press in the transcript is for. What a group or a step displaces slides away over
 * the rows it opened, so a press on the words of a reply on its way is for the row under them.
 */
export function pressedControl({ target, clientX, clientY }: PointerEvent): Element | null {
  if (!(target instanceof Element)) return null;
  const control = target.closest(CONTROL);
  if (control) return control;
  return standingUnder(target, clientX, clientY).find((node) => node.matches(CONTROL)) ?? null;
}
