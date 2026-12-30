import type { HTMLAttributes } from 'react';

/**
 * One grey bar of an outline: where a line, a control or a table will be. `className` gives its
 * size, such as `h-3 w-24`, as tall as what comes, so nothing moves when it arrives. The outline
 * around it is hidden from a screen reader and says in words that something is loading.
 */
export function Bone({ className, ...props }: HTMLAttributes<HTMLSpanElement>) {
  return (
    <span
      {...props}
      className={`ui-bone block rounded bg-surface-hover motion-safe:animate-pulse ${className}`}
    />
  );
}
