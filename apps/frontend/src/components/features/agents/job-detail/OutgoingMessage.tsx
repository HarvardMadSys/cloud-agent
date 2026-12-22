'use client';

import { useT } from '@/components/providers';
import { UserMessage } from '../conversation/MessageBubbles';

/** A sent message the conversation does not show yet, as the transcript draws it. */
export interface OutgoingMessageView {
  prompt: string;
  /** Until the server has it. */
  sending: boolean;
}

/** The message `useOutgoingMessage` keeps on screen, where its turn will start. */
export function OutgoingMessage({ message }: { message: OutgoingMessageView | null }) {
  const t = useT();
  const sending = message?.sending ?? false;
  return (
    <>
      {message ? (
        <div data-outgoing-message="">
          <div className={sending ? 'opacity-60' : undefined}>
            <UserMessage text={message.prompt} />
          </div>
        </div>
      ) : null}
      {/* Mounted, empty, before any send: a screen reader announces a status
          region's text when it changes, not one that appears already filled. */}
      <p
        role="status"
        className={sending ? '-mt-2 mb-3 text-right text-[12px] text-secondary' : 'sr-only'}
      >
        {sending ? t('transcript.sending') : ''}
      </p>
    </>
  );
}
