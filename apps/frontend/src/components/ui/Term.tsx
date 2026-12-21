import type { ReactNode } from 'react';

/** How a word that explains itself on hover looks: a dotted underline and a help pointer. */
export const TERM_CLASS =
  'cursor-help underline decoration-muted decoration-dotted underline-offset-2';

/**
 * A term with a short explanation as its hover text (`title`), the way the
 * Context tab's numbers carry their definitions. The dotted underline shows
 * that the explanation is there.
 */
export function Term({ tip, children }: { tip: string; children: ReactNode }) {
  return (
    <span title={tip} className={TERM_CLASS}>
      {children}
    </span>
  );
}
