import type { HTMLAttributes } from 'react';

/**
 * What stands in the place of a list with nothing in it. `className` gives the text size and the
 * margins.
 */
export function EmptyState({
  className = 'text-sm',
  children,
  ...props
}: HTMLAttributes<HTMLParagraphElement>) {
  return (
    <p {...props} className={`text-secondary ${className}`}>
      {children}
    </p>
  );
}
