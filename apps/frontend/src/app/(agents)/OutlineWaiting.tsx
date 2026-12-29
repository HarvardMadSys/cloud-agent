'use client';

import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import { useSkeleton } from '@/lib/useSkeleton';

/**
 * What stands under the heading, drawn once the wait is long enough to need it. A page whose own
 * outline is drawn under the same `name` goes on from this one (`useSkeleton`).
 */
export function Waiting({ name, children }: { name: string; children: ReactNode }) {
  const t = useT();
  const { phase } = useSkeleton(true, name);
  return (
    <>
      <p role="status" className="sr-only">
        {t('common.loading')}
      </p>
      <div aria-hidden="true" className={phase === 'waiting' ? 'invisible' : 'ui-enter'}>
        {children}
      </div>
    </>
  );
}
