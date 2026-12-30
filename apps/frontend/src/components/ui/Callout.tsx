import type { HTMLAttributes, ReactNode } from 'react';

const TONE = {
  /** Something needs the reader's attention, and nothing has failed. */
  warning: 'border-status-warning/30 bg-status-warning-tint',
  error: 'border-status-error/30 bg-status-error-tint',
};

/**
 * A tinted box that sets a note apart from the text around it. Its words are in the page's own
 * ink; the tint only marks them. The caller gives the role, and in `className` the text size and
 * the margins.
 */
export function Callout({
  tone = 'warning',
  as: Tag = 'div',
  className = 'text-sm',
  children,
  ...props
}: HTMLAttributes<HTMLElement> & {
  tone?: keyof typeof TONE;
  /** `span` inside text, `p` for one sentence. */
  as?: 'div' | 'p' | 'span';
  children: ReactNode;
}) {
  return (
    <Tag
      {...props}
      className={`rounded-lg border px-3 py-2 text-foreground ${TONE[tone]} ${className}`}
    >
      {children}
    </Tag>
  );
}
