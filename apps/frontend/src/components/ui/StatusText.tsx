import type { ReactNode } from 'react';

/** What a state means, for every state shown in colour: `StatusText`'s dot and `Badge`'s fill. */
export type StatusTone = 'success' | 'info' | 'warning' | 'error' | 'neutral';

const DOT: Record<StatusTone | 'busy', string> = {
  success: 'bg-status-success-mark',
  info: 'bg-status-info-mark',
  warning: 'bg-status-warning-mark',
  error: 'bg-status-error-mark',
  neutral: 'bg-border-strong',
  busy: 'bg-data-in-use',
};

/**
 * A state in words, with a dot in front that repeats it in colour. The words carry the state; the
 * dot is hidden from a screen reader and out of the baseline, so the words line up with the text
 * beside them. They take the size and ink of the text around them; `neutral` is quieter.
 */
export function StatusText({
  tone = 'neutral',
  dot = true,
  className = '',
  children,
}: {
  /** `busy` is in use by something that is not a turn. */
  tone?: StatusTone | 'busy';
  dot?: boolean;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      className={`inline-flex items-baseline gap-2 ${tone === 'neutral' ? 'text-secondary' : ''} ${className}`}
    >
      {dot ? (
        <span
          aria-hidden="true"
          className={`h-1.5 w-1.5 shrink-0 self-center rounded-full ${DOT[tone]}`}
        />
      ) : null}
      {children}
    </span>
  );
}
