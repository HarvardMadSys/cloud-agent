'use client';

import '@/lib/i18n/dictionaries/sideChats';
import { useT } from '@/components/providers/LocaleProvider';
import type { useAttachments } from '../attachments/useAttachments';
import type { WaitingSend } from '../composer/useMessageSend';
import { WaitingInBox } from '../composer/WaitingToSend';
import type { AgentJob } from '../types';
import { RetryNotice } from '@/components/ui/RetryNotice';

/** What the side chat says below its message box. */
export function SideChatNotices({
  status,
  sendWhenReady,
  waiting,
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
  /** A message waits for the server to be back. */
  waiting: WaitingSend | null;
  unavailable: boolean;
  current: Pick<AgentJob, 'archivedAt'> | null;
  draft: string;
  setDraft: (draft: string) => void;
  attachments: Pick<ReturnType<typeof useAttachments>, 'entries'>;
  resetAttachments: () => void;
  error: string | null;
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
      <WaitingInBox waiting={waiting} />
      {unavailable ? (
        <p className="mt-2 text-xs text-secondary">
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
        <RetryNotice
          layout="inline"
          className="mt-2 text-xs"
          message={
            <>
              {failure.startsWith('sideChat.') ? t(failure as Parameters<typeof t>[0]) : failure}
              {recoverable ? (
                <>
                  {' '}
                  <button
                    type="button"
                    onClick={() => void restart()}
                    className="ui-focus-ring rounded underline underline-offset-2"
                  >
                    {t('sideChat.restart')}
                  </button>
                </>
              ) : null}
            </>
          }
          onRetry={error ? retry : loadError ? reload : undefined}
        />
      ) : null}
    </>
  );
}

function SideChatProgress({ status, sendWhenReady }: { status: string; sendWhenReady: boolean }) {
  const t = useT();
  return (
    <>
      {status === 'waiting' ? (
        <p role="status" className="mt-2 text-xs text-secondary">
          {t('sideChat.waiting')}
        </p>
      ) : null}
      {sendWhenReady ? (
        <p role="status" className="mt-2 text-xs text-secondary">
          {t('sideChat.sendsWhenReady')}
        </p>
      ) : null}
    </>
  );
}
