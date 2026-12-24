'use client';

import { useCallback, useEffect, useRef, useState, type ClipboardEvent } from 'react';
import type { AttachmentLimits } from '@/lib/attachmentLimits';
import { formatFileSize } from '@/lib/metricFormat';
import { isSafeUploadPath, isUploadNameTooLong, uploadPathFor } from '@/lib/attachmentPath';
import { imagesFromClipboard } from '@/lib/clipboardImages';
import { filesFromDataTransfer } from '@/lib/dataTransferFiles';
import { deleteAttachment, uploadAttachment } from '@/lib/api/attachments';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';
import type { Translator } from '@/lib/i18n/translate';
import { droppedFiles } from './droppedFiles';

/** One picked file. A rejected one stays in the list with its reason and is never sent. */
export interface AttachmentEntry {
  key: string;
  path: string;
  size: number;
  status: 'uploading' | 'ready' | 'rejected';
  id?: number;
  error?: string;
  /** A local object URL for a picked image, revoked with the entry. */
  previewUrl?: string;
}

/** A local URL for an image; none leaves the file chip. */
function previewUrlFor(file: File, path: string): string | undefined {
  // A file in a folder is drawn as the folder's chip, so it must not hold a handle of its own.
  if (!file.type.startsWith('image/') || path.includes('/')) return undefined;
  try {
    return URL.createObjectURL(file);
  } catch {
    return undefined;
  }
}

function revokePreview(url: string | undefined): void {
  if (url) URL.revokeObjectURL?.(url);
}

/**
 * The composer's attachments, checked against `limits` (from /config) as they are picked. Until it
 * answers only the path is checked, and the control plane refuses what does not fit.
 */
export function useAttachments(t: Translator, limits: AttachmentLimits | undefined) {
  const [entries, setEntries] = useState<AttachmentEntry[]>([]);
  /** Drops whose folders are still being walked. */
  const [reading, setReading] = useState(0);
  const mounted = useMountedRef();
  const nextKey = useRef(0);
  // A running tally rather than `entries`: a multi-file pick is admitted before any of it is in
  // state.
  const tally = useRef({ count: 0, bytes: 0 });
  // Outside React state, so that a removal and a late upload cannot release the same slot twice.
  const reservations = useRef(
    new Map<string, { path: string; size: number; id?: number; previewUrl?: string }>(),
  );
  const release = useCallback((key: string) => {
    const reservation = reservations.current.get(key);
    if (!reservation) return;
    reservations.current.delete(key);
    tally.current.count -= 1;
    tally.current.bytes -= reservation.size;
    revokePreview(reservation.previewUrl);
    return reservation;
  }, []);
  // Submissions naming these uploads, and the uploads one of them delivered.
  const sending = useRef(new Set<Promise<unknown>>());
  const claimed = useRef(new Set<number>());
  const unsent = useCallback(
    () =>
      [...reservations.current.values()].flatMap((reservation) =>
        reservation.id === undefined || claimed.current.has(reservation.id) ? [] : [reservation.id],
      ),
    [],
  );

  // A staged upload counts against its owner's quota until it is sent or deleted, so leaving the
  // composer discards what was never sent.
  useEffect(() => {
    const onPageHide = (event: PageTransitionEvent) => {
      // A page kept for Back returns with these files on screen; a request in flight may name them.
      if (event.persisted || sending.current.size) return;
      for (const id of unsent()) void deleteAttachment(id, { keepalive: true }).catch(() => {});
    };
    window.addEventListener('pagehide', onPageHide);
    const pending = sending.current;
    const delivered = claimed.current;
    const held = reservations.current;
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      const ids = unsent();
      // An upload still in flight deletes itself on arrival (see `add`).
      for (const reservation of held.values()) revokePreview(reservation.previewUrl);
      held.clear();
      tally.current = { count: 0, bytes: 0 };
      // Deleting a file that a submission in flight names would fail it, so wait for its answer.
      void Promise.allSettled([...pending]).then(() => {
        for (const id of ids) {
          if (!delivered.has(id)) void deleteAttachment(id).catch(() => {});
        }
      });
    };
  }, [unsent]);

  /** Track a submission naming the ready uploads, so leaving keeps them for it. */
  const whileSending = useCallback(<T>(request: Promise<T>): Promise<T> => {
    const named = [...reservations.current.values()].flatMap((reservation) =>
      reservation.id === undefined ? [] : [reservation.id],
    );
    sending.current.add(request);
    void request
      .then(
        () => named.forEach((id) => claimed.current.add(id)),
        () => {},
      )
      .finally(() => sending.current.delete(request));
    return request;
  }, []);

  const add = useCallback(
    (files: File[]) => {
      if (files.length === 0) return;
      const queued: AttachmentEntry[] = [];
      for (const file of files) {
        const key = `a${nextKey.current++}`;
        const path = uploadPathFor(file);
        const entry: AttachmentEntry = { key, path, size: file.size, status: 'uploading' };
        const reject = (error: string) => queued.push({ ...entry, status: 'rejected', error });
        if (isUploadNameTooLong(path)) {
          reject(t('attach.errorNameTooLong'));
          continue;
        }
        if (!isSafeUploadPath(path, limits?.max_path_length ?? Infinity)) {
          reject(t('attach.errorPath'));
          continue;
        }
        // The server stores no empty file and refuses the request without naming the reason.
        if (file.size === 0) {
          reject(t('attach.errorEmpty'));
          continue;
        }
        // The server refuses the whole message for two files at one path.
        if ([...reservations.current.values()].some((held) => held.path === path)) {
          reject(t('attach.errorDuplicate'));
          continue;
        }
        if (limits && file.size > limits.max_file_bytes) {
          reject(t('attach.errorFileTooLarge', { limit: formatFileSize(limits.max_file_bytes) }));
          continue;
        }
        if (limits && tally.current.count + 1 > limits.max_files) {
          reject(t('attach.errorTooMany', { limit: limits.max_files }));
          continue;
        }
        if (limits && tally.current.bytes + file.size > limits.max_total_bytes) {
          reject(t('attach.errorTotalTooLarge', { limit: formatFileSize(limits.max_total_bytes) }));
          continue;
        }
        tally.current.count += 1;
        tally.current.bytes += file.size;
        const previewUrl = previewUrlFor(file, path);
        reservations.current.set(key, { path, size: file.size, previewUrl });
        queued.push({ ...entry, previewUrl });
        void uploadAttachment(file, path, () => reservations.current.has(key))
          .then((saved) => {
            const reservation = reservations.current.get(key);
            if (!reservation) {
              // Removed/reset uploads can finish after their slot is gone.
              void deleteAttachment(saved.id).catch(() => {});
              return;
            }
            reservation.id = saved.id;
            setEntries((old) =>
              old.map((row) => (row.key === key ? { ...row, status: 'ready', id: saved.id } : row)),
            );
          })
          .catch((cause: unknown) => {
            // Give the slot back, so that the next pick is admitted against what is held.
            if (!release(key)) return;
            const refused = {
              previewUrl: undefined,
              status: 'rejected' as const,
              error: getErrorMessage(cause),
            };
            setEntries((old) => old.map((row) => (row.key === key ? { ...row, ...refused } : row)));
          });
      }
      setEntries((old) => [...old, ...queued]);
    },
    [limits, release, t],
  );

  const onPaste = useCallback(
    (event: ClipboardEvent<HTMLTextAreaElement>) => {
      const images = imagesFromClipboard(event.clipboardData);
      if (images.length === 0) return;
      event.preventDefault();
      add(images);
    },
    [add],
  );

  /** `notify` is told what the drop left out, and why. */
  const addDropped = useCallback(
    async (transfer: DataTransfer, notify: (notice: string) => void) => {
      setReading((count) => count + 1);
      try {
        const found = await filesFromDataTransfer(transfer);
        // Added after the composer has gone, they would be uploaded with nothing left to discard
        // them.
        if (mounted.current) add(droppedFiles(found, notify, t));
      } catch {
        // The browser's own words for this are not in the reader's language.
        if (mounted.current) notify(t('attach.dropFailed'));
      } finally {
        setReading((count) => count - 1);
      }
    },
    [add, mounted, t],
  );

  const remove = useCallback(
    (keys: string[]) => {
      const gone = new Set(keys);
      for (const key of gone) {
        const going = release(key);
        // Best effort: the control plane collects a staged upload that nobody claims.
        if (going?.id !== undefined) void deleteAttachment(going.id).catch(() => {});
      }
      setEntries((old) => old.filter((entry) => !gone.has(entry.key)));
    },
    [release],
  );

  const reset = useCallback(() => {
    for (const reservation of reservations.current.values()) revokePreview(reservation.previewUrl);
    reservations.current.clear();
    tally.current = { count: 0, bytes: 0 };
    setEntries([]);
  }, []);

  const live = entries.filter((entry) => entry.status !== 'rejected');
  return {
    entries,
    add,
    addDropped,
    onPaste,
    remove,
    reset,
    whileSending,
    /** The files `ids` names, as their turn's prompt shows them. */
    sent: live.flatMap((entry) =>
      entry.id === undefined ? [] : [{ path: entry.path, sizeBytes: entry.size }],
    ),
    /** What the create request sends. Empty until every upload has landed. */
    ids: live.flatMap((entry) => (entry.id === undefined ? [] : [entry.id])),
    /** Something chosen has no id yet: a send now would leave it out. */
    uploading: reading > 0 || live.some((entry) => entry.status === 'uploading'),
  };
}
