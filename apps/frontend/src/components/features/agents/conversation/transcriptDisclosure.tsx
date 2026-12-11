'use client';

import { createContext, useContext, useEffect, useRef, useState } from 'react';

import type { TranscriptPresentation } from './transcriptPresentation';

export type DisclosureState = {
  expanded: boolean;
  presentation?: TranscriptPresentation;
};

// A compact process body is unmounted while folded. Its small state store
// remembers the reader's disclosures without retaining the transcript DOM.
export const ProcessDisclosureState = createContext<Map<string, DisclosureState> | null>(null);

/**
 * Whether one of the transcript's disclosures is open: as the reader left it
 * under the same presentation, or else open only in the detailed one. A change
 * of presentation resets it.
 */
export function useToolDisclosure(key: string, presentation?: TranscriptPresentation) {
  const states = useContext(ProcessDisclosureState);
  const [expanded, setExpanded] = useState(() => {
    const saved = states?.get(key);
    return saved && saved.presentation === presentation
      ? saved.expanded
      : presentation === 'detailed';
  });
  const previousPresentation = useRef(presentation);
  useEffect(() => {
    if (previousPresentation.current === presentation) return;
    previousPresentation.current = presentation;
    setExpanded(presentation === 'detailed');
  }, [presentation]);
  useEffect(() => {
    states?.set(key, { expanded, presentation });
  }, [states, key, expanded, presentation]);
  return [expanded, setExpanded] as const;
}
