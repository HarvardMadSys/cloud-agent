import { listAgentConversations, listAgentProjects } from '@/lib/api/agents';
import { awaitsRead, startRead } from '@/lib/usePoll';

export type ConversationReader = typeof listAgentConversations;
type Query = Parameters<ConversationReader>[0];
type Page = Awaited<ReturnType<ConversationReader>>;
type Read = {
  query: Query;
  signal?: AbortSignal;
  resolve: (page: Page) => void;
  reject: (cause: unknown) => void;
  detach: () => void;
};

/**
 * What the sidebar's lists are read through. They share one poll, and a list's next read drops the
 * answer of the one before it, so the poll waits for requests that are still out. A request counts
 * from when it is sent: a list of many pages, or one that waits in the queue below, may take longer
 * than the poll waits for one answer.
 */
export function createSidebarReads() {
  const out = new Set<AbortController>();
  function noted<Args extends unknown[], Answer>(read: (...args: Args) => Promise<Answer>) {
    return (...args: Args) => {
      const request = startRead();
      out.add(request);
      return read(...args).finally(() => out.delete(request));
    };
  }
  return {
    projects: noted(listAgentProjects),
    conversations: noted(listAgentConversations),
    /** Whether the poll should leave the requests that are out to answer. */
    awaited: () => [...out].some(awaitsRead),
  };
}

/** Bound initial loads and full resyncs without discarding any loaded depth. */
export function createSidebarReadQueue(read: ConversationReader) {
  const waiting: Read[] = [];
  let active = 0;
  function drain() {
    while (active < 2 && waiting.length) {
      const next = waiting.shift()!;
      if (next.signal?.aborted) {
        next.detach();
        continue;
      }
      active += 1;
      void Promise.resolve()
        .then(() => read(next.query, next.signal))
        .then(next.resolve, next.reject)
        .finally(() => {
          next.detach();
          active -= 1;
          drain();
        });
    }
  }
  const enqueue: ConversationReader = (query, signal) =>
    new Promise<Page>((resolve, reject) => {
      const abort = () => reject(new DOMException('Aborted', 'AbortError'));
      if (signal?.aborted) return abort();
      signal?.addEventListener('abort', abort, { once: true });
      waiting.push({
        query,
        signal,
        resolve,
        reject,
        detach: () => signal?.removeEventListener('abort', abort),
      });
      drain();
    });
  return enqueue;
}
