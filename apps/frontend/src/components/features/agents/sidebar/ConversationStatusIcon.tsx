'use client';

import { useT } from '@/components/providers';

import type { AgentJob } from '../types';

export type RowStatus = 'queued' | 'running' | 'failed' | 'signIn' | 'stopped' | 'done' | 'idle';

const ROW_STATUS_KEYS = {
  queued: 'conversation.state.queued',
  running: 'conversation.state.running',
  failed: 'conversation.state.failed',
  signIn: 'conversation.state.signIn',
  stopped: 'conversation.state.stopped',
  done: 'conversation.state.done',
  idle: 'conversation.state.idle',
} as const;

/**
 * What a sidebar row's icon says: the conversation's activity and, for one at
 * rest, how its latest turn ended. A turn that finished without a pull request
 * (`needs_review`) is done as well. One whose agent waits for its owner's
 * sign-in to their own plan has not gone wrong: signing in is its next step.
 */
export function rowStatus(job: StatusJob): RowStatus {
  if (job.conversationState === 'failed' && job.failureCause === 'subscription_sign_in_required') {
    return 'signIn';
  }
  if (job.conversationState !== 'idle') return job.conversationState;
  if (job.state === 'cancelled') return 'stopped';
  if (job.state === 'done' || job.state === 'needs_review') return 'done';
  return 'idle';
}

type StatusJob = Pick<AgentJob, 'state' | 'conversationState' | 'failureCause'>;

const SLOT = 'flex h-3 w-3 shrink-0 items-center justify-center';

function stroke(path: string, className: string) {
  return (
    <svg className={`h-3 w-3 ${className}`} viewBox="0 0 12 12" fill="none" aria-hidden="true">
      <path
        d={path}
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** The shape for each state at rest; the spinner has its own element. */
const GLYPHS: Record<Exclude<RowStatus, 'running'>, React.ReactNode> = {
  done: stroke('M2.5 6.5 5 9l4.5-5.5', 'text-muted'),
  failed: stroke('m3.5 3.5 5 5m0-5-5 5', 'text-status-error'),
  signIn: <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-status-warning" />,
  stopped: <span aria-hidden="true" className="h-2 w-2 rounded-[2px] bg-muted/70" />,
  queued: <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-muted/60" />,
  idle: <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full border border-muted/60" />,
};

/**
 * The state icon at the start of a sidebar row: a spinner while running, a
 * dot while queued, a check when done, a square when stopped, a red cross
 * when failed and an amber dot while waiting for a sign-in. Each carries its
 * name as a label and a tooltip; `id` lets the row's link take it as its
 * description.
 */
export function ConversationStatusIcon({ job, id }: { job: StatusJob; id?: string }) {
  const t = useT();
  const status = rowStatus(job);
  const label = t(ROW_STATUS_KEYS[status]);
  if (status === 'running') {
    return (
      <span
        id={id}
        role="img"
        aria-label={label}
        title={label}
        className="h-3 w-3 animate-spin rounded-full border-[1.5px] border-muted/60 border-t-transparent motion-reduce:animate-none"
      />
    );
  }
  return (
    <span id={id} role="img" aria-label={label} title={label} className={SLOT}>
      {GLYPHS[status]}
    </span>
  );
}
