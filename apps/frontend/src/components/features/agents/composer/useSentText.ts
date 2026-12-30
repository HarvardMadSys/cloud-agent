'use client';

import { useEffect, useRef, useState } from 'react';
import type { ComposerDraftStore } from './useComposerDraft';

/**
 * Saves New task's draft, which is its text and its choices in one, and keeps a text that was sent
 * out of it. The box shows that text until the page of its task has come, and is New task's again
 * once the reader changes it or the send fails.
 */
export function useSentText(
  store: ComposerDraftStore,
  text: string,
  draftWith: (text: string) => string,
) {
  const [sent, setSent] = useState<{ text: string; choices: string } | null>(null);
  const isSent = sent?.text === text;
  const unsent = isSent ? '' : text;
  const draft = draftWith(unsent);
  // The choices went with the text. Those made since are kept.
  const value = isSent && draft === sent.choices ? '' : draft;
  useEffect(() => store.setValue(value), [store, value]);
  const shown = useRef(text);
  shown.current = text;

  /** Sends the text with `create`. Storage keeps it until that is answered. */
  async function send<T>(create: () => Promise<T>): Promise<T> {
    const held = store.capture();
    store.hold(held);
    setSent({ text, choices: draftWith('') });
    try {
      const created = await create();
      store.acknowledge(held);
      return created;
    } catch (cause) {
      // A text the reader has changed or deleted meanwhile does not come back.
      if (shown.current === text) store.restore(held);
      else store.acknowledge(held);
      setSent(null);
      throw cause;
    }
  }

  return { unsent, send };
}
