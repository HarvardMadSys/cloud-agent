import toast from 'react-hot-toast';

import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { saveFile } from '@/lib/saveFile';
import { toSessionLog } from './trajectory';

// The task log: every stored event of a conversation as one NDJSON file, saved
// from the Trajectory's toolbar and from the task's menu. Both buttons name the
// action and carry the download icon, and both show a notice when the file goes
// to the browser, since a download otherwise changes nothing on the page.

/** A downward arrow onto a tray: the icon of every button that saves a file. */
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

/** Hand the events to the browser's download as `filename`, and say the download started. */
export function saveTaskLog(
  events: (AgentJobEventApi | AgentThreadEventApi)[],
  filename: string,
  t: Translator,
): void {
  saveFile(new Blob([toSessionLog(events)], { type: 'application/x-ndjson' }), filename);
  toast.success(t('taskActions.downloadLogStarted', { file: filename }));
}
