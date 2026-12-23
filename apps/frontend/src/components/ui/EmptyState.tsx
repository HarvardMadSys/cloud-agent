import type { HTMLAttributes } from 'react';

const BOX = 'rounded-lg border border-dashed border-border px-4 py-6 text-center';

/**
 * What stands in the place of a list with nothing in it. `className` gives the text size and the
 * margins.
 */
export function EmptyState({
  as: Tag = 'p',
  boxed = false,
  className = 'text-sm',
  children,
  ...props
}: HTMLAttributes<HTMLElement> & {
  /** `li` in the list itself, `div` where it holds more than words. */
  as?: 'p' | 'li' | 'div';
  /** Outlined, where the rows would be in a box. */
  boxed?: boolean;
}) {
  return (
    <Tag {...props} className={`text-secondary ${boxed ? `${BOX} ` : ''}${className}`}>
      {children}
    </Tag>
  );
}
