'use client';

import { useLayoutEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import { GlideOnChange, slideFrom } from '@/lib/glide';
import { motionAllowed, UI_DURATION_ENTER_MS, UI_EASE, UI_SHIFT_SM_PX } from '@/lib/motion';
import { UserMessage } from '../conversation/MessageBubbles';

/** A sent message the conversation does not show yet, as the transcript draws it. */
export interface OutgoingMessageView {
  prompt: string;
  /** Until the server has it. */
  sending: boolean;
}

/** The bubble, rising from the composer once: it stays mounted until its turn is drawn. */
function OutgoingBubble({ message }: { message: OutgoingMessageView }) {
  const bubble = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = bubble.current;
    if (!element || !motionAllowed(element)) return;
    element.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: UI_DURATION_ENTER_MS,
      easing: UI_EASE,
    });
    slideFrom(element, 2 * UI_SHIFT_SM_PX);
  }, []);
  return (
    <div ref={bubble} data-outgoing-message="">
      <div className={`transition-opacity ${message.sending ? 'opacity-60' : ''}`}>
        <UserMessage text={message.prompt} />
      </div>
    </div>
  );
}

/** The message `useOutgoingMessage` keeps on screen, where its turn will start. */
export function OutgoingMessage({ message }: { message: OutgoingMessageView | null }) {
  const t = useT();
  const place = useRef<HTMLDivElement>(null);
  const sending = message?.sending ?? false;
  return (
    <div ref={place}>
      {/* The conversation moves up to make room for it. When its turn takes its
          place, the message is drawn where it stood and nothing moves. */}
      <GlideOnChange target={place} on={message ? 1 : 0} enabled={!message} />
      {message ? <OutgoingBubble message={message} /> : null}
      {/* Mounted, empty, before any send: a screen reader announces a status
          region's text when it changes, not one that appears already filled. */}
      <p
        role="status"
        className={sending ? '-mt-2 mb-3 text-right text-[12px] text-secondary' : 'sr-only'}
      >
        {sending ? t('transcript.sending') : ''}
      </p>
    </div>
  );
}
