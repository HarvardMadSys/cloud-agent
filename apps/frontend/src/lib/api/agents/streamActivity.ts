// Which jobs this tab holds an event stream open for, and each event those
// streams deliver. `streamAgentJob` reports both. A view that needs to know only
// *that* a turn's events arrived (the conversation totals under the composer)
// listens here instead of reading on a clock, and keeps a slow clock only for
// while no stream is open.

/** An event arrived, the job's first stream opened, or its last one closed. */
export type JobStreamActivity = 'event' | 'open' | 'closed';
type Listener = (activity: JobStreamActivity) => void;

/** Open connections per job: two views may stream the same job. */
const openStreams = new Map<string, number>();
const listeners = new Map<string, Set<Listener>>();

function notify(jobId: string, activity: JobStreamActivity): void {
  for (const listener of [...(listeners.get(jobId) ?? [])]) {
    try {
      listener(activity);
    } catch {
      // A listener's failure must never reach the stream that reported to it.
    }
  }
}

/** Whether this tab holds an open event stream for the job. */
export function isJobStreamOpen(jobId: string): boolean {
  return (openStreams.get(jobId) ?? 0) > 0;
}

/** Hear each event the job's streams deliver, and when the first opens or the last closes. */
export function onJobStreamActivity(jobId: string, listener: Listener): () => void {
  const held = listeners.get(jobId) ?? new Set<Listener>();
  listeners.set(jobId, held);
  held.add(listener);
  return () => {
    held.delete(listener);
    if (held.size === 0 && listeners.get(jobId) === held) listeners.delete(jobId);
  };
}

/** A connection the server accepted, before any of its frames. */
export function reportJobStreamOpened(jobId: string): void {
  const count = (openStreams.get(jobId) ?? 0) + 1;
  openStreams.set(jobId, count);
  if (count === 1) notify(jobId, 'open');
}

/** That connection ended, for whatever reason. */
export function reportJobStreamClosed(jobId: string): void {
  const count = openStreams.get(jobId) ?? 0;
  if (count === 0) return;
  if (count > 1) {
    openStreams.set(jobId, count - 1);
    return;
  }
  openStreams.delete(jobId);
  notify(jobId, 'closed');
}

/** One stored event the stream delivered. */
export function reportJobStreamEvent(jobId: string): void {
  notify(jobId, 'event');
}
