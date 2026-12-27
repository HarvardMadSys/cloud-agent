import { playTrick } from './tricks';

/**
 * Nimbo on the task box hops once, as it does at a poke. What moves is the figure inside its
 * button, which stays for the pointer. In the reader's hand it keeps still.
 */
export function hop(): void {
  const button = document.querySelector<HTMLElement>('button.ui-nimbo:not(.ui-nimbo-standing)');
  const figure = button?.firstElementChild;
  if (button?.dataset.mood !== 'held' && figure instanceof HTMLElement) playTrick(figure, 0);
}
