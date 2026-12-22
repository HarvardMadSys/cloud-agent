import toast from 'react-hot-toast';

import type { Translator } from '@/lib/i18n/translate';
import { saveFile } from '@/lib/saveFile';
import type { StoredEvent } from './trajectorySteps';
import { toSessionLog } from './trajectory';

export function DownloadIcon({ className = 'h-3.5 w-3.5' }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      className={`shrink-0 ${className}`}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="M12 4v11m0 0-4-4m4 4 4-4M5 19h14" />
    </svg>
  );
}

/**
 * Save the events as one NDJSON file, and say so, since a download otherwise changes nothing on
 * the page.
 */
export function saveTaskLog(events: StoredEvent[], filename: string, t: Translator): void {
  saveFile(new Blob([toSessionLog(events)], { type: 'application/x-ndjson' }), filename);
  toast.success(t('taskActions.downloadLogStarted', { file: filename }));
}
