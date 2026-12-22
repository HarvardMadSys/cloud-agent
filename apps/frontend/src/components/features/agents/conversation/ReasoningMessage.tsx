'use client';

import { useT } from '@/components/providers';
import type { AgentEvent } from '../types';

/** Reasoning with no text yet: the line that says the agent is reasoning. */
export function ReasoningMessage(_props: { event: Extract<AgentEvent, { kind: 'thinking' }> }) {
  const t = useT();
  return (
    <div
      aria-label={t('transcript.reasoningLabel')}
      className="flex items-center gap-1.5 py-2 text-[13px] text-reasoning"
    >
      <ThoughtIcon />
      {/* The words are swept by a band of light while the agent reasons. */}
      <span className="ui-reasoning-live">{t('transcript.reasoningLive')}</span>
    </div>
  );
}

/** A four-pointed spark: the mark of reasoning, in the line's own ink. */
function ThoughtIcon() {
  return (
    <svg
      aria-hidden="true"
      className="h-3.5 w-3.5 shrink-0"
      viewBox="0 0 16 16"
      fill="currentColor"
    >
      <path d="M8 1.5c.3 3.4 1.6 5.2 5 6.5-3.4 1.3-4.7 3.1-5 6.5-.3-3.4-1.6-5.200-5-6.5 3.4-1.3 4.7-3.1 5-6.5Z" />
    </svg>
  );
}
