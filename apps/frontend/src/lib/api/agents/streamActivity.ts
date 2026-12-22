// Which jobs this tab streams, and each event delivered. A view that needs to know only that events
// arrived listens here instead of reading on a clock.

export type JobStreamActivity = 'event' | 'open' | 'closed';
type Listener = (activity: JobStreamActivity) => void;

/** Two views may stream the same job. */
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

export function isJobStreamOpen(jobId: string): boolean {
  return (openStreams.get(jobId) ?? 0) > 0;
}

export function onJobStreamActivity(jobId: string, listener: Listener): () => void {
  const held = listeners.get(jobId) ?? new Set<Listener>();
  listeners.set(jobId, held);
  held.add(listener);
  return () => {
    held.delete(listener);
    if (held.size === 0 && listeners.get(jobId) === held) listeners.delete(jobId);
  };
}

export function reportJobStreamOpened(jobId: string): void {
  const count = (openStreams.get(jobId) ?? 0) + 1;
  openStreams.set(jobId, count);
  if (count === 1) notify(jobId, 'open');
}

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

export function reportJobStreamEvent(jobId: string): void {
  notify(jobId, 'event');
}
