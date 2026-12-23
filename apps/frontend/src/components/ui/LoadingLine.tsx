import type { ReactNode } from 'react';

/**
 * What a page says while it reads something that has no outline to draw, or something it is doing.
 * `className` gives the text size and the margins, those of the line that takes its place.
 */
export function LoadingLine({
  className = 'text-sm',
  children,
}: {
  className?: string;
  children: ReactNode;
}) {
  return (
    <p role="status" className={`text-muted ${className}`}>
      {children}
    </p>
  );
}
