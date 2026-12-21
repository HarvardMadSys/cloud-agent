'use client';

import { useT } from '@/components/providers/LocaleProvider';
import type { useAttachments } from '../attachments/useAttachments';
import type { AgentJob } from '../types';
import { ErrorText } from '@/components/ui/ErrorText';

/**
 * What the side chat says below its message box: that it waits for the main
 * task to finish, that it is archived or lost (with a button to discard what
 * was left unsent), and what failed, with restart and retry.
 */
export function SideChatNotices({
  status,
  sendWhenReady,
  unavailable,
  current,
  draft,
  setDraft,
  attachments,
  resetAttachments,
  error,
  loadError,
  actionError,
  recoverable,
  restart,
  retry,
  reload,
}: {
  status: string;
  /** A message waits for the side chat to be ready, and is sent then. */
  sendWhenReady: boolean;
  unavailable: boolean;
  current: Pick<AgentJob, 'archivedAt'> | null;
  draft: string;
  setDraft: (draft: string) => void;
  attachments: Pick<ReturnType<typeof useAttachments>, 'entries'>;
  resetAttachments: () => void;
  /** The side chat could not be opened. */
  error: string | null;
  /** Its turn could not be loaded. */
  loadError: string | null;
  /** A `sideChat.*` key, or the service's words, from a send or stop. */
  actionError: string | null;
  recoverable: boolean;
  restart: () => Promise<void>;
  retry: () => void;
  reload: () => void;
}) {
  const t = useT();
  const failure = error ?? loadError ?? actionError;
  return (
    <>
      <SideChatProgress status={status} sendWhenReady={sendWhenReady} />
      {unavailable ? (
        <p className="mt-2 text-xs text-gray-500 dark:text-gray-400">
          {current?.archivedAt ? t('sideChat.archived') : t('sideChat.lost')}
        </p>
      ) : null}
      {unavailable && (draft || attachments.entries.length) ? (
        <button
          type="button"
          onClick={() => {
            setDraft('');
            resetAttachments();
          }}
          className="mt-2 text-xs underline"
        >
          {t('sideChat.discard')}
        </button>
      ) : null}
      {failure ? (
        <ErrorText as="div" role="alert" className="mt-2 text-xs">
          {failure.startsWith('sideChat.') ? t(failure as Parameters<typeof t>[0]) : failure}
          {recoverable ? (
            <button type="button" onClick={() => void restart()} className="ml-2 underline">
              {t('sideChat.restart')}
            </button>
          ) : null}
          {error || loadError ? (
            <button type="button" onClick={error ? retry : reload} className="ml-2 underline">
              {t('sideChat.retry')}
            </button>
          ) : null}
        </ErrorText>
      ) : null}
    </>
  );
}

/** What the side chat waits for: the main task, and itself for a message held until then. */
function SideChatProgress({ status, sendWhenReady }: { status: string; sendWhenReady: boolean }) {
  const t = useT();
  return (
    <>
      {status === 'waiting' ? (
        <p role="status" className="mt-2 text-xs text-gray-500 dark:text-gray-400">
          {t('sideChat.waiting')}
        </p>
      ) : null}
      {sendWhenReady ? (
        <p role="status" className="mt-2 text-xs text-gray-500 dark:text-gray-400">
          {t('sideChat.sendsWhenReady')}
        </p>
      ) : null}
    </>
  );
}
