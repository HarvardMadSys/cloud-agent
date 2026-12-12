import { MAX_DROP_DEPTH, type DroppedFiles } from '@/lib/dataTransferFiles';
import type { Translator } from '@/lib/i18n/translate';

/**
 * The files to attach from a drop, once `notify` has been told how many items
 * the drop could not add and why. Reading a drop leaves out a file the browser
 * cannot read and anything nested too deep, and the person who dropped them
 * would otherwise never learn they are missing.
 */
export function droppedFiles(
  { files, skipped }: DroppedFiles,
  notify: (notice: string) => void,
  t: Translator,
): File[] {
  const { unreadable, tooDeep } = skipped;
  const notices: string[] = [];
  if (unreadable) {
    const key = unreadable === 1 ? 'attach.dropUnreadableOne' : 'attach.dropUnreadable';
    notices.push(t(key, { count: unreadable }));
  }
  if (tooDeep) {
    const key = tooDeep === 1 ? 'attach.dropTooDeepOne' : 'attach.dropTooDeep';
    notices.push(t(key, { count: tooDeep, depth: MAX_DROP_DEPTH }));
  }
  if (notices.length) notify(notices.join(' '));
  return files;
}
