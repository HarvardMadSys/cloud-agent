// The stored log of a task's turns, saved as a file.

import toast from 'react-hot-toast';

import { readAttemptRecords, readTrajectory } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { saveFile } from '@/lib/saveFile';
import type { AttemptLog } from '@/lib/api/agents/spans';

/**
 * Save every stored record of `attempts` as one NDJSON file, and say so, since a download otherwise
 * changes nothing on the page.
 */
export async function saveLog(
  attempts: readonly AttemptLog[],
  filename: string,
  t: Translator,
  signal?: AbortSignal,
): Promise<void> {
  const lines: string[] = [];
  let isWhole = true;
  for (const { job_id, turn_no, attempt_no, attempt_id } of attempts) {
    const { records, whole } = await readAttemptRecords(job_id, attempt_id, { signal });
    isWhole &&= whole;
    for (const record of records) {
      lines.push(JSON.stringify({ turn_no, attempt_no, ...record }));
    }
  }
  signal?.throwIfAborted();
  saveFile(new Blob([lines.join('\n')], { type: 'application/x-ndjson' }), filename);
  const started = isWhole ? 'taskActions.downloadLogStarted' : 'taskActions.downloadLogPartial';
  toast.success(t(started, { file: filename }));
}

/**
 * Save the log of the whole conversation that `jobId` is a turn of. It is read from the server, so
 * the file is whole whatever the page has loaded.
 */
export async function saveTaskLog(
  jobId: string,
  filename: string,
  t: Translator,
  signal?: AbortSignal,
): Promise<void> {
  const attempts = (await readTrajectory(jobId, { signal })) ?? [];
  await saveLog(attempts.reverse(), filename, t, signal);
}
