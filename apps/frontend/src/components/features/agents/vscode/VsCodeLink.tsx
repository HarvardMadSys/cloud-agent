'use client';

import { useT } from '@/components/providers';
import { buttonClass } from '@/components/ui/Button';

/** A page load of its own: the page has its own Content-Security-Policy (`runsWebAssembly`). */
export function VsCodeLink({ jobId, offered }: { jobId: string; offered?: boolean }) {
  const t = useT();
  if (!offered) return null;
  return (
    <div className="flex shrink-0 border-b border-border px-3 py-1.5">
      <a
        href={`/vscode/${encodeURIComponent(jobId)}`}
        target="_blank"
        rel="noopener"
        className={buttonClass('ghost', 'compact')}
      >
        {t('vscode.open')}
      </a>
    </div>
  );
}
