import toast from 'react-hot-toast';

import type { Translator } from '@/lib/i18n/translate';
import { saveFile } from '@/lib/saveFile';
import type { StoredEvent } from './trajectorySteps';
import { toSessionLog } from './trajectory';

/**
 * Save the events as one NDJSON file, and say so, since a download otherwise changes nothing on
 * the page.
 */
export function saveTaskLog(events: StoredEvent[], filename: string, t: Translator): void {
  saveFile(new Blob([toSessionLog(events)], { type: 'application/x-ndjson' }), filename);
  toast.success(t('taskActions.downloadLogStarted', { file: filename }));
}
