'use client';

import { useLayoutEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import { arriveUnder, GlideOnChange } from '@/lib/glide';
import type { WaitingSend } from '../composer/useMessageSend';
import { WaitingToSend } from '../composer/WaitingToSend';
import { UserMessage } from '../conversation/MessageBubbles';
import { TurnActionRow } from '../conversation/TurnActionRow';
import type { TurnParts } from '../conversation/TurnSection';
import type { AttachedFile } from '../types';
import { WaitingLine } from './WaitingLine';

/** A sent message the conversation does not show yet, as the transcript draws it. */
export interface OutgoingMessageView {
  prompt: string;
  /** The files sent with it. */
  attachments: AttachedFile[];
  /** Until the server has it. */
  sending: boolean;
  /** The server is out of reach, and it goes once that is back. */
  waiting?: WaitingSend | null;
}

function OutgoingStatus({ sending, waiting }: Pick<OutgoingMessageView, 'sending' | 'waiting'>) {
  const t = useT();
  if (waiting) {
    return (
      <WaitingLine>
        <WaitingToSend waiting={waiting} />
      </WaitingLine>
    );
  }
  return (
    // `OutgoingArrival` tells a screen reader that it is being sent.
    <div aria-hidden={sending || undefined}>
      <WaitingLine>{t(sending ? 'transcript.sending' : 'jobPage.waitingToStart')}</WaitingLine>
    </div>
  );
}

const notYet = () => undefined;

/**
 * The turn a sent message is about to start, drawn as that turn is while it waits for a host, so
 * nothing moves when the page has read it: the actions it will have keep their places.
 */
export function outgoingTurnParts(
  { prompt, attachments, sending, waiting }: OutgoingMessageView,
  {
    displayNo,
    rewindable,
  }: {
    displayNo: number;
    /** Its message will offer Edit & rewind. */
    rewindable: boolean;
  },
): TurnParts {
  return {
    displayNo,
    outgoing: true,
    opening: (
      <>
        {null}
        <UserMessage
          key="prompt"
          text={prompt}
          attachments={attachments}
          sending={sending}
          busy
          onRewind={rewindable ? notYet : undefined}
        />
      </>
    ),
    underRows: <OutgoingStatus {...{ sending, waiting }} />,
    end: (
      <div className="invisible">
        <TurnActionRow jobId="outgoing" onOpenRun={notYet} />
      </div>
    ),
  };
}

/**
 * Stands after the last turn. When a message is sent, the conversation moves up to make room for
 * its turn, which comes up under it.
 */
export function OutgoingArrival({
  message,
  sending,
}: {
  message: OutgoingMessageView | null;
  /** Retry, Resume or Watch PR is sending a message, which is not drawn until its turn is. */
  sending: boolean;
}) {
  const t = useT();
  const place = useRef<HTMLDivElement>(null);
  const shown = message !== null;
  const wasShown = useRef(shown);
  useLayoutEffect(() => {
    const arrives = shown && !wasShown.current;
    wasShown.current = shown;
    const turn = place.current?.previousElementSibling;
    if (arrives && turn instanceof HTMLElement) arriveUnder(turn, turn.previousElementSibling);
  }, [shown]);
  return (
    <div ref={place}>
      <GlideOnChange target={place} on={shown ? 1 : 0} enabled={!shown} />
      {/* Mounted, empty, before any send: a screen reader announces a status region's text when
          it changes, not one that appears already filled. */}
      <p role="status" className="sr-only">
        {message?.waiting
          ? t('transcript.waitsForConnection')
          : sending || message?.sending
            ? t('transcript.sending')
            : ''}
      </p>
    </div>
  );
}
