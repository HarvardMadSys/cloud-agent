'use client';

import { useLayoutEffect, useRef } from 'react';
import { leaveGhost } from '@/lib/exitGhost';

/**
 * A dialog whose code is still downloading shows a loading dialog first
 * (`ComposerDialogLoading`), and React swaps the two in one update. The scrim
 * is already up by then, so the dialog that takes over must not fade it in a
 * second time, and the loading dialog must not fade out over it.
 *
 * `released` is true from the moment a loading dialog is removed until the
 * update that removed it has finished; `taken` says a dialog arrived in that
 * same update.
 */
let released = false;
let taken = false;

/**
 * For the loading dialog, directly inside its root. Closed by the reader, the
 * root fades out as any dialog does (`ExitGhost`); replaced by the dialog it
 * stood in for, it just goes.
 */
export function LoadingDialogExit() {
  const mark = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const root = mark.current?.parentElement;
    return () => {
      released = true;
      taken = false;
      // Asked in a microtask, after the layout effects of whatever this
      // update mounted, so a dialog taking over has said so by then.
      if (root) leaveGhost(root, { when: () => !root.isConnected && !taken });
      queueMicrotask(() => {
        released = false;
        taken = false;
      });
    };
  }, []);
  return <span ref={mark} hidden />;
}

/**
 * For a dialog a loading dialog may stand in for, directly inside its root.
 * Arriving in place of one, its scrim and panel skip their entrance: the
 * scrim is already there, and a panel fading in where one stood would blink.
 * The entrance is switched off on the elements themselves, before the first
 * paint, and lasts as long as they do, which is one opening.
 */
export function AfterLoadingDialog() {
  const mark = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const root = mark.current?.parentElement;
    if (!released || !root) return;
    taken = true;
    for (const part of root.querySelectorAll<HTMLElement>('.ui-scrim, .ui-dialog-panel')) {
      part.style.animation = 'none';
    }
  }, []);
  return <span ref={mark} hidden />;
}
