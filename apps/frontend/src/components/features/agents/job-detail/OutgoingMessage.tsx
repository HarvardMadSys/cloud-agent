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
  if (!message) return null;
  return (
    <div data-outgoing-message="">
      <div className={message.sending ? 'opacity-60' : undefined}>
        <UserMessage text={message.prompt} />
      </div>
      {message.sending ? (
        <p role="status" className="-mt-2 mb-3 text-right text-[11px] text-muted">
          {t('transcript.sending')}
        </p>
      ) : null}
    </div>
  );
}
