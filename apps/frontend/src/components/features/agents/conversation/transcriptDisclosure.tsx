'use client';

import { createContext } from 'react';

import type { TranscriptPresentation } from './transcriptPresentation';

export type DisclosureState = {
  expanded: boolean;
  presentation?: TranscriptPresentation;
};

// A compact process body is unmounted while folded. Its small state store
// remembers the reader's disclosures without retaining the transcript DOM.
export const ProcessDisclosureState = createContext<Map<string, DisclosureState> | null>(null);

export function Chevron({ className = '' }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      className={`h-4 w-4 ${className}`}
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="m9 18 6-6-6-6" />
    </svg>
  );
}
