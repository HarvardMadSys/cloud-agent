import type { KeyboardEvent } from 'react';
import { stepTarget } from './listKeys';

/**
 * For native radio buttons whose choice does more than tick them: the arrow keys, Home and End move
 * focus without choosing, and Space (natively) or Enter chooses the focused one.
 */
export function moveWithoutChoosing(event: KeyboardEvent<HTMLElement>) {
  const radios = [...event.currentTarget.querySelectorAll<HTMLInputElement>('input[type="radio"]')];
  const at = radios.indexOf(event.target as HTMLInputElement);
  if (at < 0) return;
  if (event.key === 'Enter') {
    event.preventDefault();
    radios[at].click();
    return;
  }
  const next = stepTarget(event, at, radios.length, { wrap: true, arrows: 'both' });
  if (next === null) return;
  event.preventDefault();
  radios[next].focus();
}
