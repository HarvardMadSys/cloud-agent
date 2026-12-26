import { motionAllowed, UI_DURATION_GENTLE_MS, UI_EASE } from '@/lib/motion';

/** Each poke in a row is answered by the next of these. */
export function playTrick(element: HTMLElement, index: number) {
  if (!motionAllowed(element)) return;
  const timing = { duration: UI_DURATION_GENTLE_MS, easing: UI_EASE };
  if (index % 3 === 0) {
    element.animate(
      [
        { transform: 'scale(1.12, 0.84)' },
        { transform: 'translateY(-26px) scale(0.94, 1.08)', offset: 0.45 },
        { transform: 'scale(1.08, 0.9)', offset: 0.8 },
        { transform: 'none' },
      ],
      timing,
    );
  } else if (index % 3 === 1) {
    element.animate(
      [
        { transform: 'translateY(0) rotateY(0)' },
        { transform: 'translateY(-18px) rotateY(180deg)' },
        { transform: 'translateY(0) rotateY(360deg)' },
      ],
      timing,
    );
  } else {
    element.animate(
      [
        { transform: 'rotate(0)' },
        { transform: 'rotate(-13deg)' },
        { transform: 'rotate(11deg)' },
        { transform: 'rotate(-6deg)' },
        { transform: 'rotate(0)' },
      ],
      timing,
    );
  }
}
