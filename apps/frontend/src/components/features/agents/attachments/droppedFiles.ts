import { MAX_DROP_DEPTH, MAX_DROP_FILES, type DroppedFiles } from '@/lib/dataTransferFiles';
import type { Translator } from '@/lib/i18n/translate';

/** The files to attach from a drop, once `notify` has been told what the drop left out and why. */
export function droppedFiles(
  { files, skipped }: DroppedFiles,
  notify: (notice: string) => void,
  t: Translator,
): File[] {
  const { unreadable, tooDeep, tooMany } = skipped;
  const notices: string[] = [];
  if (unreadable) {
    const key = unreadable === 1 ? 'attach.dropUnreadableOne' : 'attach.dropUnreadable';
    notices.push(t(key, { count: unreadable }));
  }
  if (tooDeep) {
    const key = tooDeep === 1 ? 'attach.dropTooDeepOne' : 'attach.dropTooDeep';
    notices.push(t(key, { count: tooDeep, depth: MAX_DROP_DEPTH }));
  }
  if (tooMany) notices.push(t('attach.dropTooMany', { limit: MAX_DROP_FILES }));
  if (notices.length) notify(notices.join(' '));
  return files;
}
