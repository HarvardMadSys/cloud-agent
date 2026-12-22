import { endsEvents, type AgentJobApi, type AgentThreadEventsPage } from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { isActiveJobState } from './conversationJob';

/** How long a conversation that has been read waits for its events, to be drawn with them. */
export const EVENTS_WAIT_MS = 100;

type Read = Promise<AgentThreadEventsPage | undefined>;

export interface EarlyEvents {
  /**
   * Done once the events of the turn whose row was read are here too, or have taken too long.
   * `ahead` is their page read after the row, when there is one.
   */
  beside: (row: AgentJobApi, ahead: Promise<AgentThreadEventsPage> | undefined) => Promise<void>;
  /** The page, once it is read: for an ended turn that has no page read after its row. */
  page: () => Read;
}

/**
 * An early page that more events follow, as the start of the read after the row: only the end of a
 * log can lack events that were stored since.
 */
export function startOf(
  page: AgentThreadEventsPage | undefined,
): Promise<AgentThreadEventsPage> | undefined {
  return page && !endsEvents(page) ? Promise.resolve(page) : undefined;
}

async function within(ms: number, read: Promise<unknown>): Promise<void> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<void>((resolve) => {
    timer = setTimeout(resolve, ms);
  });
  // A failed read is the caller's to make again.
  await Promise.race([read.catch(() => undefined), late]);
  clearTimeout(timer);
}

/**
 * Asks for a conversation's first events beside its turn's row. The steps and texts of a turn stand
 * over its reply, and push it down when they are drawn after it.
 *
 * A turn stores every event before it ends, so this page is only known to be whole once it has been
 * read again after a row that says it ended. A running turn's is dropped: its stream brings more.
 */
export function earlyEvents(
  reads: AgentReadScope,
  jobId: string,
  signal: AbortSignal,
): EarlyEvents {
  const own = new AbortController();
  signal.addEventListener('abort', () => own.abort(), { once: true });
  let read: Read | undefined = reads.readEventsEarly(jobId, own.signal);
  return {
    beside: async (row, ahead) => {
      if (ahead || isActiveJobState(row.state)) {
        own.abort();
        read = undefined;
      }
      const shown = ahead ?? read;
      if (shown && !isActiveJobState(row.state)) await within(EVENTS_WAIT_MS, shown);
    },
    page: async () => read,
  };
}
