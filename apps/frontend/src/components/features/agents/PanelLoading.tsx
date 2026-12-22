'use client';

import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useSkeleton } from '@/lib/useSkeleton';

/**
 * What a panel says until it has its code or its data. A load that answers quickly draws no words,
 * and one label that takes the place of the same one goes on from it. Assistive technology hears
 * it at once.
 */
export function PanelLoading({ label }: { label: TranslationKey }) {
  const t = useT();
  const { phase } = useSkeleton(true, label);
  return (
    <p
      role="status"
      className={`p-4 text-sm text-secondary ${phase === 'waiting' ? 'opacity-0' : ''}`}
    >
      {t(label)}
    </p>
  );
}
