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
 * Whether a call's or a run's details are open: Detailed opens them, the other
 * presentations close them, and the reader's own choice holds until the
 * presentation changes, kept in the store while a folded process is unmounted.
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
