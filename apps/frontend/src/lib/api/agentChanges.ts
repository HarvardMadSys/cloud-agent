// The signed-in owner's change stream, one connection per tab. It replays nothing: `hello` and
// `resync` tell the tab to read its lists again, unless a first `hello` shows that nothing changed
// since the page was opened.

import type { AgentJobApi, AgentJobUsageApi } from './agents';
import { fetchWithAuth } from './client';
import { pause, reconnectDelay, retryAfterMs } from './reconnect';
import { type SseFrame, splitFrames } from './sse';
import { watchConnection } from './streamWatchdog';

export const CHANGES_RECONNECT_MIN_MS = 1_000;
const CHANGES_RECONNECT_MAX_MS = 30_000;

export interface AgentJobChangeApi {
  id: string;
  deleted?: boolean;
  thread_id?: string;
  revision?: number;
  state?: AgentJobApi['state'];
  conversation_state?: AgentJobApi['conversation_state'];
  waiting_for_sign_in?: boolean;
  published_pr_url?: string | null;
}

export interface AgentThreadChangeApi {
  id: string;
  deleted?: boolean;
  revision?: number;
  title?: string;
  title_source?: AgentJobApi['title_source'];
  pinned_at?: string | null;
  archived_at?: string | null;
  deleted_at?: string | null;
  updated_at?: string | null;
  /** Moved by every goal write: how a push tells a goal write from a stored answer. */
  goal_revision?: number;
}

/**
 * `usage` names a job, `queue` and `question` a conversation. Each means "read that again",
 * except a `usage` that comes with its value.
 */
const AGENT_CHANGE_HINTS = ['usage', 'queue', 'question'] as const;
export type AgentChangeHint = (typeof AGENT_CHANGE_HINTS)[number];

export interface StreamAgentChangesOptions {
  signal: AbortSignal;
  /**
   * `quietMs`, given only when the first connection came up unbroken: for how long before `hello`
   * the server knows that nothing changed.
   */
  onSync: (live: boolean, quietMs?: number) => void;
  onJob: (change: AgentJobChangeApi) => void;
  onThread: (change: AgentThreadChangeApi) => void;
  onHint: (kind: AgentChangeHint, id: string, usage?: AgentJobUsageApi) => void;
  onDisconnect: () => void;
}

/** Hand one frame of the stream to its callback. `unbroken`: the first connection still holds. */
function deliverFrame(frame: SseFrame, opts: StreamAgentChangesOptions, unbroken: boolean): void {
  let data: unknown;
  try {
    data = JSON.parse(frame.data);
  } catch {
    return;
  }
  if (!data || typeof data !== 'object') return;
  const record = data as Record<string, unknown>;
  if (frame.event === 'hello' || frame.event === 'resync') {
    const quietMs = record.quiet_ms;
    if (frame.event === 'hello' && unbroken && typeof quietMs === 'number')
      opts.onSync(record.live === true, quietMs);
    else opts.onSync(record.live === true);
  } else if (typeof record.id === 'string') {
    if (frame.event === 'job') opts.onJob(record as unknown as AgentJobChangeApi);
    else if (frame.event === 'thread') opts.onThread(record as unknown as AgentThreadChangeApi);
    else if ((AGENT_CHANGE_HINTS as readonly string[]).includes(frame.event)) {
      const usage = record.usage;
      if (frame.event === 'usage' && usage && typeof usage === 'object')
        opts.onHint('usage', record.id, usage as AgentJobUsageApi);
      else opts.onHint(frame.event as AgentChangeHint, record.id);
    }
  }
}

/**
 * Resolves `unavailable` when the deployment pushes nothing (404) or the session is over (401/403):
 * the tab then keeps reading on its own clocks.
 */
export async function streamAgentChanges(
  opts: StreamAgentChangesOptions,
): Promise<'aborted' | 'unavailable'> {
  const { signal } = opts;
  let delay = CHANGES_RECONNECT_MIN_MS;
  let unbroken = true;
  const reconnectLater = async (floorMs?: number) => {
    unbroken = false;
    opts.onDisconnect();
    await pause(reconnectDelay(delay, floorMs), signal);
    delay = Math.min(delay * 2, CHANGES_RECONNECT_MAX_MS);
  };
  while (!signal.aborted) {
    const connection = watchConnection(signal);
    let resp: Response;
    try {
      resp = await fetchWithAuth('/v1/agent/changes', {
        headers: { Accept: 'text/event-stream' },
        signal: connection.signal,
      });
    } catch {
      connection.close();
      if (signal.aborted) break;
      await reconnectLater();
      continue;
    }
    if ([401, 403, 404].includes(resp.status)) {
      connection.close();
      return 'unavailable';
    }
    if (!resp.ok || !resp.body) {
      connection.close();
      await reconnectLater(retryAfterMs(resp));
      continue;
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    try {
      while (true) {
        const { done, value } = await connection.read(reader);
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { frames, rest } = splitFrames(buffer);
        buffer = rest;
        for (const frame of frames) {
          if (frame.event === 'hello') delay = CHANGES_RECONNECT_MIN_MS;
          deliverFrame(frame, opts, unbroken);
        }
      }
    } catch {
    } finally {
      connection.close();
      reader.releaseLock();
    }
    if (signal.aborted) break;
    await reconnectLater();
  }
  return 'aborted';
}
