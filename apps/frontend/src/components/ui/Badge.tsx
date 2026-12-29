import type { ReactNode } from 'react';
import type { StatusTone } from './StatusText';

const TONES: Record<StatusTone | 'accent', string> = {
  success: 'bg-status-success-tint text-status-success',
  info: 'bg-status-info-tint text-status-info',
  warning: 'bg-status-warning-tint text-status-warning',
  error: 'bg-status-error-tint text-status-error',
  neutral: 'bg-surface-hover text-secondary',
  accent: 'bg-accent-subtle text-accent',
};

export type BadgeTone = keyof typeof TONES;

/**
 * A word or two in a pill beside a name. A state carries a `dot`; a label such as Default does not.
 * `accent` marks what is new or in use.
 */
export function Badge({
  tone = 'neutral',
  dot = false,
  id,
  children,
}: {
  tone?: BadgeTone;
  dot?: boolean;
  id?: string;
  children: ReactNode;
}) {
  return (
    <span
      id={id}
      className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-[12px] font-medium leading-4 ${TONES[tone]}`}
    >
      {dot ? <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current" /> : null}
      {children}
    </span>
  );
}
