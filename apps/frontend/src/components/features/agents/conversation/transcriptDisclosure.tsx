'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type SetStateAction,
} from 'react';

import type { TranscriptPresentation } from './transcriptPresentation';

export type DisclosureState = {
  expanded: boolean;
  presentation?: TranscriptPresentation;
};

// A folded process body is unmounted; this store remembers its disclosures without the DOM.
export const ProcessDisclosureState = createContext<Map<string, DisclosureState> | null>(null);

/**
 * As the reader left it under the same presentation, or else open only in the detailed one. The
 * third value says the reader opened it here with a press: only then does what it shows arrive
 * (`ui-arrive`), so a transcript does not fade in row by row as it is opened or scrolled.
 */
export function useToolDisclosure(key: string, presentation?: TranscriptPresentation) {
  const states = useContext(ProcessDisclosureState);
  const [expanded, setExpanded] = useState(() => {
    const saved = states?.get(key);
    return saved && saved.presentation === presentation
      ? saved.expanded
      : presentation === 'detailed';
  });
  const [pressed, setPressed] = useState(false);
  const press = useCallback((value: SetStateAction<boolean>) => {
    setPressed(true);
    setExpanded(value);
  }, []);
  const previousPresentation = useRef(presentation);
  useEffect(() => {
    if (previousPresentation.current === presentation) return;
    previousPresentation.current = presentation;
    setExpanded(presentation === 'detailed');
    setPressed(false);
  }, [presentation]);
  useEffect(() => {
    states?.set(key, { expanded, presentation });
  }, [states, key, expanded, presentation]);
  return [expanded, press, expanded && pressed] as const;
}
