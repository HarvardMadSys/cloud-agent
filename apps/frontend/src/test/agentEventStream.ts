// Random agent event logs for tests that compare two readings of the same log:
// every kind a runtime records, in the orders runtimes record them, from a
// fixed seed so a failure names the stream that found it.

import type { AgentJobEventApi } from '@/lib/api/agents';

/** mulberry32: the same stream for the same seed, on every run. */
export function random(seed: number) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * A turn's events as runtimes record them, chosen at random: calls and their
 * results (some repeated, missing or delegated), answers streamed as pieces,
 * reasoning (plain, native and Codex), milestones, collaboration calls, plans,
 * records that name native items before or after the notifications that use
 * them, new attempts and, rarely, an attempt or event id seen out of order.
 */
export function eventStream(seed: number, { plain = false } = {}) {
  const roll = random(seed);
  const chance = (p: number) => roll() < p;
  const pick = <T>(items: readonly T[]): T => items[Math.floor(roll() * items.length)];
  let id = 0;
  let attempt = 1;
  let serial = 0;
  const calls: string[] = [];
  const previews: string[] = [];
  const items: string[] = [];
  const unnamed: string[] = [];
  const collab: string[] = [];
  const at = () => (chance(0.7) ? new Date(Date.UTC(2026, 0, 1, 0, 0, id)).toISOString() : null);
  const make = (
    event_type: string,
    payload: Record<string, unknown>,
    attemptId = attempt,
  ): AgentJobEventApi => {
    // Rarely the same id twice, which a log read whole folds by its last record.
    if (plain || !(id > 0 && chance(0.01))) id += 1;
    return { id, attempt_id: attemptId, seq: id, event_type, payload, created_at: at() };
  };
  const codex = (method: string, params: Record<string, unknown>) =>
    make('raw', { protocol: 'codex-app-server', notification: { method, params } });
  const known = (pool: string[], prefix: string, reuse: number) => {
    const name = pool.length && chance(reuse) ? pick(pool) : `${prefix}-${++serial}`;
    if (!pool.includes(name)) pool.push(name);
    return name;
  };

  // Weighted kinds; the ones a plain stream (one runtime's ordinary turn) never records last.
  const kinds: Array<[number, () => AgentJobEventApi]> = [
    [
      8,
      () => {
        const reuse = !plain && calls.length > 0 && chance(0.06);
        const callId = chance(0.08) ? '' : reuse ? pick(calls) : known(calls, 'call', 0);
        const payload: Record<string, unknown> = {
          ...(chance(0.3) ? { usage_id: `msg-${Math.floor(roll() * 4)}` } : {}),
          name: pick(['Bash', 'Read', 'Edit', 'Agent', 'update_plan', 'TodoWrite']),
          input: chance(0.2) ? { todos: [{ content: 'step', status: 'completed' }] } : { id },
          ...(callId ? { id: callId } : {}),
        };
        if (chance(0.15)) payload.native_tool_request = true;
        if (chance(0.1)) payload.exit_code = pick([0, 1]);
        if (chance(0.1)) payload.output = `inline ${id}`;
        if (chance(0.08)) payload.parent_tool_use_id = calls.length ? pick(calls) : 'parent';
        if (chance(0.05)) payload.native_tool_status = pick(['completed', 'cancelled', 'failed']);
        return make('tool_use', payload);
      },
    ],
    [
      7,
      () => {
        const payload: Record<string, unknown> = { content: chance(0.15) ? '' : `out ${id}\nmore` };
        if (!chance(0.1)) payload.tool_use_id = calls.length && !chance(0.08) ? pick(calls) : 'x';
        if (chance(0.1)) payload.is_error = true;
        if (chance(0.05)) payload.native_tool_status = 'cancelled';
        if (chance(0.05)) payload.truncated = true;
        if (chance(0.06)) payload.parent_tool_use_id = 'parent';
        return make('tool_result', payload);
      },
    ],
    [
      5,
      () => {
        const payload: Record<string, unknown> = { text: chance(0.1) ? '' : `answer ${id}` };
        if (previews.length && chance(0.5)) {
          payload.preview_id = previews.splice(Math.floor(roll() * previews.length), 1)[0];
        } else if (chance(0.1)) payload.preview_id = `preview-${++serial}`;
        if (chance(0.05)) payload.parent_tool_use_id = 'parent';
        return make('message', payload);
      },
    ],
    [
      5,
      () =>
        make('raw', {
          protocol: 'reply-preview',
          preview_id: known(previews, 'preview', 0.7),
          delta: `piece ${id} `,
          ...(chance(0.1) ? { reset: true } : {}),
        }),
    ],
    [
      4,
      () =>
        make('thinking', {
          text: chance(0.3) ? pick(['', '  ']) : `thought ${id}`,
          ...(chance(0.05) ? { parent_tool_use_id: 'parent' } : {}),
        }),
    ],
    [
      3,
      () => {
        // Names an item: sometimes one an earlier raw record already used.
        const item = unnamed.length && chance(0.4) ? unnamed.shift()! : known(items, 'item', 0.5);
        const blocks = [
          { channel: 'summary', text: `s ${id}`, parts: [`s ${id}`, 'more'] },
          { channel: 'reasoning', text: `r ${id}` },
        ];
        return make('thinking', {
          text: `reasoning ${id}`,
          native_item_id: item,
          stream_state: pick(['delta', 'snapshot', 'delta']),
          stream_channel: pick(['summary', 'reasoning']),
          ...(chance(0.2) ? { reasoning_blocks: blocks } : {}),
        });
      },
    ],
    [
      4,
      () => {
        const phase = pick([
          'started',
          'init',
          'system',
          'checked_out',
          'workspace_ready',
          'result',
          'publishing',
          'api_retry',
          'rate_limit',
          'turn_started',
          'cancelled_by_owner',
          'thinking_tokens',
        ]);
        const payload: Record<string, unknown> = { phase };
        if (phase === 'started') payload.sandbox_backend = pick(['container', 'process']);
        if (phase === 'checked_out') payload.reused = chance(0.5);
        if (phase === 'api_retry') Object.assign(payload, { retry_delay_ms: 2000, attempt: 1 });
        if (phase === 'rate_limit') payload.info = { status: pick(['rejected', 'allowed']) };
        if (chance(0.05)) payload.parent_tool_use_id = 'parent';
        return make('lifecycle', payload);
      },
    ],
    [
      4,
      () => {
        const item = known(items, 'item', 0.6);
        const method = pick([
          'item/started',
          'item/updated',
          'item/completed',
          'item/reasoning/summaryTextDelta',
          'item/reasoning/textDelta',
          'item/agentMessage/delta',
        ]);
        if (!method.startsWith('item/') || method.split('/').length > 2) {
          return codex(method, {
            itemId: item,
            delta: `delta ${id} `,
            summaryIndex: pick([0, 1]),
            contentIndex: pick([0, 1]),
          });
        }
        return codex(method, {
          item: {
            type: pick(['reasoning', 'agentMessage', 'reasoning']),
            id: item,
            text: `text ${id}`,
            summary: [`summary ${id}`],
            ...(chance(0.5) ? { content: [`content ${id}`, 'part'] } : {}),
            ...(chance(0.05) ? { status: 'failed' } : {}),
          },
        });
      },
    ],
    [
      1,
      () =>
        codex('turn/plan/updated', {
          turnId: `turn-${attempt}`,
          explanation: 'why',
          plan: [{ step: 'one', status: pick(['pending', 'inProgress', 'completed']) }],
        }),
    ],
    [1, () => codex(pick(['turn/started', 'turn/completed']), {})],
    [
      1,
      () =>
        codex('item/commandExecution/outputDelta', {
          itemId: calls.length ? pick(calls) : 'cmd',
          delta: 'output\n',
        }),
    ],
    [
      2,
      () => {
        const type = pick(['usage', 'diff', 'user_message', 'error', 'attempt_superseded']);
        return make(type, type === 'error' ? { detail: 'boom' } : { text: `said ${id}` });
      },
    ],
    [
      2,
      () =>
        // The counters of a model message, which may name the message they belong to.
        make('usage', {
          input_tokens: 100,
          output_tokens: 20,
          ...(chance(0.6) ? { usage_id: `msg-${Math.floor(roll() * 4)}` } : {}),
          ...(chance(0.1) ? { usage_scope: 'attempt' } : {}),
        }),
    ],
    [1, () => make('input', { text: `prompt ${id}`, ...(chance(0.2) ? { truncated: true } : {}) })],
    [
      1,
      () =>
        make('tool_output', {
          tool_use_id: calls.length && chance(0.8) ? pick(calls) : 'orphan',
          text: `partial ${id}`,
        }),
    ],
    [
      1,
      () => {
        attempt += 1;
        return make('lifecycle', {
          phase: 'started',
          sandbox_backend: 'container',
          sandbox_runtime: 'io.containerd.kata.v2',
        });
      },
    ],
  ];
  if (!plain) {
    kinds.push(
      [
        2,
        () =>
          codex(pick(['item/started', 'item/updated', 'item/completed']), {
            item: {
              type: 'collabAgentToolCall',
              id: known(collab, 'collab', 0.6),
              tool: pick(['spawnAgent', 'wait', 'sendInput']),
              status: pick(['inProgress', 'completed', 'interrupted']),
              receiverThreadIds: [`thread-${id}`],
              agentsStates: {},
            },
          }),
      ],
      [
        2,
        () => {
          // Another runtime's raw record naming an item no record has named yet.
          const item = `raw-${++serial}`;
          unnamed.push(item);
          return make('raw', {
            text: JSON.stringify({
              method: pick(['item/started', 'item/updated', 'item/completed']),
              params: {
                item: { type: pick(['reasoning', 'agentMessage']), id: item, text: `raw ${id}` },
              },
            }),
          });
        },
      ],
      [
        1,
        () =>
          // Names an item for the protocol reading only.
          make('message', {
            text: `named ${id}`,
            native_item_id: unnamed.length ? unnamed.shift()! : known(items, 'item', 0.5),
          }),
      ],
      // An attempt numbered before every other: the log has to be read again.
      [0.3, () => make('lifecycle', { phase: 'init' }, 0)],
    );
  }
  const total = kinds.reduce((sum, [weight]) => sum + weight, 0);
  const one = () => {
    let at = roll() * total;
    for (const [weight, kind] of kinds) {
      at -= weight;
      if (at < 0) return kind();
    }
    return kinds[0][1]();
  };
  return {
    roll,
    attempt: () => attempt,
    batch: () => Array.from({ length: chance(0.8) ? 1 : 1 + Math.floor(roll() * 4) }, one),
  };
}
