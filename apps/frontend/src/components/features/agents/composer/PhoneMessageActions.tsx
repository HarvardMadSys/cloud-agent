'use client';

import { useEffect, useRef } from 'react';
import { useT } from '@/components/providers';
import { SendMark } from './ConversationComposer';

const ROUND =
  'ui-focus-ring ui-press inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full';

/** The longest a second tap on Send comes after the first. */
const SECOND_TAP_MS = 400;

/** Stop, but not for a second tap on the Send that Stop has just taken the place of. */
function useStop(onStop: () => void, sends: boolean) {
  const sent = useRef<number | null>(null);
  const was = useRef(sends);
  useEffect(() => {
    if (was.current && !sends) sent.current = performance.now();
    was.current = sends;
  }, [sends]);
  return () => {
    if (sent.current !== null && performance.now() - sent.current < SECOND_TAP_MS) return;
    onStop();
  };
}

/**
 * The end of a phone's message box: Stop while the agent runs, Send once there is something to
 * send, and nothing in the box at rest.
 */
export function PhoneMessageActions({
  live,
  stopping,
  onStop,
  drafted,
  label,
  disabled,
  busy,
}: {
  live: boolean;
  stopping: boolean;
  onStop: () => void;
  drafted: boolean;
  /** Send's name, which says when the message is sent. */
  label: string;
  disabled: boolean;
  busy: boolean;
}) {
  const t = useT();
  const sends = drafted || busy;
  const stop = useStop(onStop, sends);
  return (
    <div data-message-end="" className="flex items-center gap-1">
      {live ? (
        // Held while it stops, not disabled: a browser takes focus from a disabled control.
        <button
          type="button"
          onClick={stopping ? undefined : stop}
          aria-disabled={stopping || undefined}
          aria-label={t(stopping ? 'jobPage.stopping' : 'jobPage.stop')}
          className={`${ROUND} ui-button-held border border-border-strong text-foreground`}
        >
          <span aria-hidden="true" className="h-3.5 w-3.5 rounded-[3px] bg-current" />
        </button>
      ) : null}
      {sends ? (
        <button
          type="submit"
          disabled={disabled || busy}
          aria-label={label}
          aria-busy={busy || undefined}
          className={`${ROUND} ui-button-primary ui-icon-in disabled:cursor-not-allowed`}
        >
          <SendMark busy={busy} />
        </button>
      ) : null}
    </div>
  );
}
