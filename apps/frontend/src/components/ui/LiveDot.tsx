import type { ComponentPropsWithoutRef } from 'react';

const SIZES = { md: 'h-2 w-2', sm: 'h-1.5 w-1.5' };

/**
 * Pulses beside what is under way, in its blue. `sm` is for a line of small print. Forced colours
 * drop a ground, which is all it has: there it takes the text's colour.
 */
export function LiveDot({
  size = 'md',
  ...span
}: Omit<ComponentPropsWithoutRef<'span'>, 'className'> & { size?: keyof typeof SIZES }) {
  return (
    <span
      aria-hidden="true"
      {...span}
      className={`shrink-0 ui-pulse rounded-full bg-status-info motion-reduce:animate-none forced-colors:bg-[CanvasText] ${SIZES[size]}`}
    />
  );
}
