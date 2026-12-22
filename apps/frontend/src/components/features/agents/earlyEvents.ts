import { endsEvents, type AgentJobApi, type AgentThreadEventsPage } from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { isActiveJobState } from './conversationJob';

/** How long a conversation that has been read waits for its events, to be drawn with them. */
export const EVENTS_WAIT_MS = 100;

export interface EarlyEvents {
  /**
   * Done once the events of the turn whose row was read are here too, or have taken too long.
   * `ahead` is their page read after the row, when there is one.
   */
  beside: (row: AgentJobApi, ahead: Promise<AgentThreadEventsPage> | undefined) => Promise<void>;
  /**
   * Draws the page, now or when it comes, unless it has been dropped. One that is here and that
   * more events follow is returned instead, as the start of the read after the row: only the end of
   * a log can lack events stored since.
   */
  show: (draw: (page: AgentThreadEventsPage) => void) => Promise<AgentThreadEventsPage> | undefined;
  /** The page is no longer wanted: the read after the row has brought its first, or failed. */
  drop: () => void;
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
  let here: AgentThreadEventsPage | undefined;
  let read = reads.readEventsEarly(jobId, own.signal)?.then((page) => {
    if (read) here = page;
    return here;
  });
  const drop = () => {
    own.abort();
    read = undefined;
    here = undefined;
  };
  return {
    beside: async (row, ahead) => {
      const active = isActiveJobState(row.state);
      if (ahead || active) drop();
      const shown = ahead ?? read;
      if (shown && !active) await within(EVENTS_WAIT_MS, shown);
    },
    show: (draw) => {
      if (here && !endsEvents(here)) return Promise.resolve(here);
      if (here) draw(here);
      else void read?.then((page) => page && draw(page));
      return undefined;
    },
    drop,
  };
}
