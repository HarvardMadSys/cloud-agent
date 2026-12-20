'use client';

import { useEffect, useState } from 'react';
import { useT } from '@/components/providers';
import type { TranslationKey } from '@/lib/i18n/translate';
import type { AgentJob } from '../types';
import type { LiveNote } from '../trajectory/agentLiveStatus';

/**
 * The notes `agentLiveStatus` infers, in the reader's language. Typed by its
 * `LiveNote`, so a note added or renamed there must be given its words here.
 */
const NOTES: Record<LiveNote, TranslationKey> = {
  'Running tool call': 'liveStatus.runningTool',
  'Waiting for LLM response': 'liveStatus.waiting',
  'Receiving LLM response': 'liveStatus.receiving',
};

function ActivityTimer({ startedAt }: { startedAt?: string }) {
  const t = useT();
  const [observedAt] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const recordedAt = Date.parse(startedAt ?? '');
  const seconds = Math.max(
    0,
    Math.floor((now - (Number.isFinite(recordedAt) ? recordedAt : observedAt)) / 1000),
  );
  const minutes = Math.floor(seconds / 60);
  const elapsed = minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;

  return (
    <span
      role="timer"
      aria-label={t('liveStatus.elapsed')}
      aria-live="off"
      className="shrink-0 whitespace-nowrap tabular-nums"
    >
      {elapsed}
    </span>
  );
}

/**
 * What the running agent is doing now and for how long. Chat shows it at the
 * end of the transcript, where the agent's next output will appear (`inline`);
 * the other views show it above the composer.
 */
export function LiveAgentStatus({
  job,
  inline = false,
  hidden = false,
}: {
  job: AgentJob;
  inline?: boolean;
  /** Said elsewhere: at the end of Chat's transcript, or by the row of a request being retried. */
  hidden?: boolean;
}) {
  const t = useT();
  if (hidden || job.state !== 'running' || !job.liveNote) return null;
  const note = t(NOTES[job.liveNote]);

  return (
    <div
      className={`flex items-start gap-2.5 text-[13px] leading-5 text-gray-600 dark:text-gray-300 ${
        inline ? 'py-2' : 'mb-2 px-2'
      }`}
    >
      <span
        aria-hidden="true"
        className="mt-1.5 h-2 w-2 shrink-0 animate-pulse rounded-full bg-blue-500 motion-reduce:animate-none"
      />
      <span
        role="status"
        aria-label={t('liveStatus.region')}
        aria-live="polite"
        aria-atomic="true"
        title={note}
        className="min-w-0 flex-1 [overflow-wrap:anywhere]"
      >
        {note}
      </span>
      <ActivityTimer
        key={`${job.id}:${job.currentAttemptId ?? ''}:${job.liveNote}:${job.liveNoteStartedAt ?? ''}`}
        startedAt={job.liveNoteStartedAt}
      />
    </div>
  );
}
