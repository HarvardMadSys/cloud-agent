import { useCallback, useEffect, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import {
  previewFileRestore,
  restoreFiles,
  type FileChangesApi,
} from '@/lib/api/agents/fileRestores';
import '@/lib/i18n/dictionaries/restoreDialog';
import { failure, say, type Message } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';
import { changesFiles, type RestoreRequest } from './restoredFiles';

export interface Restore {
  /** What it would change now, or null until that is known. */
  changes: FileChangesApi | null;
  /** Whether the files are already as they would be. */
  nothing: boolean;
  /** Why they could not be compared. */
  unread: Message | null;
  compareAgain: () => void;
  busy: boolean;
  error: string | null;
  confirm: () => void;
  /** Make the next yes a request of its own, to what the files are then. */
  renew: () => void;
}

/** Compares what a restore would do to the files, and does it on a yes. */
export function useRestore({
  request,
  idle,
  whole = false,
  onDone,
  onSettled,
}: {
  request: RestoreRequest;
  /** While true, nothing is compared. */
  idle: boolean;
  /** Whether a restore of only some files is a failure. */
  whole?: boolean;
  onDone: () => void;
  /** A restore ended, or its answer did not come. */
  onSettled: () => void;
}): Restore {
  const t = useT();
  const { jobId, reverses } = request;
  const id = useRef(request.id);
  // Whether it may have been done already, although no answer said so.
  const unanswered = useRef(request.sent ?? false);
  const [changes, setChanges] = useState<FileChangesApi | null>(null);
  const [unread, setUnread] = useState<Message | null>(null);
  const [reads, setReads] = useState(0);
  const describe = useCallback((cause: unknown) => say(t, failure(cause, 'restore.failed')), [t]);
  const { busy, error, run } = useAction(describe);

  function renew() {
    id.current = crypto.randomUUID();
    unanswered.current = false;
  }

  async function confirm() {
    const done = await run(async () => {
      try {
        const restored = await restoreFiles(jobId, id.current, reverses);
        if (whole && !restored.complete) {
          renew();
          const partly = new APIError('files_partly_restored', '', 409);
          partly.wording = 'restore.partlyStopped';
          throw partly;
        }
      } catch (cause) {
        const refused = cause instanceof APIError && (cause.statusCode ?? 500) < 500;
        if (!refused) unanswered.current = true;
        // It will never be done.
        if (refused && cause.code === 'restore_outdated') renew();
        // The files may have changed since they were compared.
        setChanges(null);
        setReads((count) => count + 1);
        throw cause;
      } finally {
        onSettled();
      }
    });
    if (done) onDone();
  }

  const compared = (found: FileChangesApi) => {
    setChanges(found);
    if (!unanswered.current || changesFiles(found)) return;
    // It was done, or there is nothing left to do. Sending it again only makes that known.
    unanswered.current = false;
    void confirm();
  };
  const latest = useRef(compared);
  useEffect(() => {
    latest.current = compared;
  });

  useEffect(() => {
    setChanges(null);
    setUnread(null);
    if (idle) return undefined;
    let current = true;
    previewFileRestore(jobId, reverses).then(
      (found) => {
        if (current) latest.current(found);
      },
      (cause: unknown) => {
        if (current) setUnread(failure(cause, 'restore.compareFailed'));
      },
    );
    return () => {
      current = false;
    };
  }, [jobId, reverses, reads, idle]);

  return {
    changes,
    nothing: changes !== null && !changesFiles(changes),
    unread,
    compareAgain: () => setReads((count) => count + 1),
    busy: Boolean(busy),
    error,
    confirm: () => void confirm(),
    renew,
  };
}
