'use client';

import { useT } from '@/components/providers';
import { Spinner } from '@/components/ui/Spinner';

export function StartingVsCode() {
  const t = useT();
  return (
    <div role="status" className="fixed inset-0 flex items-center justify-center gap-3">
      <Spinner />
      {t('vscode.starting')}
    </div>
  );
}
