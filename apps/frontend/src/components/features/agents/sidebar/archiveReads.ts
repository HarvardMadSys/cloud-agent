import { awaitsRead, startRead } from '@/lib/usePoll';

/**
 * The archive's reads that are out: of its projects, and of each one's rows. The next one drops the
 * answer of the one before it, so the poll waits for them.
 */
export type ArchiveReads = Set<AbortController>;

/** The controller of a read that starts now. Whoever starts it takes it out as it ends. */
export function startArchiveRead(reads: ArchiveReads): AbortController {
  const controller = startRead();
  reads.add(controller);
  controller.signal.addEventListener('abort', () => reads.delete(controller));
  return controller;
}

export const awaitsArchive = (reads: ArchiveReads) => [...reads].some(awaitsRead);
