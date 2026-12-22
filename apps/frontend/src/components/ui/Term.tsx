import type { ReactNode } from 'react';

export const TERM_CLASS =
  'cursor-help underline decoration-muted decoration-dotted underline-offset-2';

/** A term whose explanation is its hover text. */
export function Term({ tip, children }: { tip: string; children: ReactNode }) {
  return (
    <span title={tip} className={TERM_CLASS}>
      {children}
    </span>
  );
}
