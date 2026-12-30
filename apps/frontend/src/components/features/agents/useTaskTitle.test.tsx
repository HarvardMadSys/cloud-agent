// @vitest-environment jsdom
import { asked, endedTurn, hold, resetServer, runningTurn, serve, settle } from '@/test/turnReads';
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { announceAgentSessionsChanged, onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { useAgentJob } from '@/components/features/agents/reading/useAgentJob';

const PROMPT = 'Please help me design the export function for SPRUCE_8462';
const UNNAMED = {
  task_prompt: PROMPT,
  title: 'Please help me design the export…',
  title_source: 'fallback',
} as const;
const initial = runningTurn(1, UNNAMED);
/** A turn that is over, beside another one of its conversation that is not. */
const idle = endedTurn(1, { ...UNNAMED, conversation_state: 'running' });

async function open() {
  const page = renderHook(({ id }) => useAgentJob(id), { initialProps: { id: initial.id } });
  await settle();
  return page.result;
}

beforeEach(() => {
  resetServer();
  vi.useFakeTimers();
  serve([initial]);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('automatic task title refresh', () => {
  it.each([
    ['running', initial],
    ['succeeded', endedTurn(1, UNNAMED)],
  ])(
    'shows the generated title for a %s task despite an older thread snapshot',
    async (_, task) => {
      const changed = vi.fn();
      const unsubscribe = onAgentSessionsChanged(changed);
      serve([task]);
      const result = await open();
      expect(result.current.job?.title).toBe(initial.title);
      const title = 'Name SPRUCE_8462 export function';
      serve([{ ...task, title, title_source: 'generated' }]);
      await settle(2_000);
      expect(result.current.job?.title).toBe(title);
      expect(result.current.job?.prompt).toBe(PROMPT);
      await settle(30_000);
      expect(asked('row')).toHaveLength(2);
      expect(asked('thread')).toHaveLength(1);
      expect(changed).toHaveBeenCalledExactlyOnceWith({
        threadIds: [initial.thread_id],
        title,
        titleSource: 'generated',
      });
      unsubscribe();
    },
  );
  it('bounds polling when generation does not produce a title', async () => {
    const result = await open();
    await settle(180_000);
    expect(result.current.job?.title).toBe(initial.title);
    expect(asked('row')).toHaveLength(66);
  });
  it('keeps a recovered title when an older activity refresh arrives later', async () => {
    serve([idle]);
    const result = await open();
    await settle(4_000);
    const held = hold('row');
    await settle(1_000);
    serve([{ ...idle, title: 'Export CSV', title_source: 'generated' }]);
    await settle(1_000);
    expect(result.current.job?.title).toBe('Export CSV');
    await held.release(() => idle);
    expect(result.current.job?.title).toBe('Export CSV');
  });
  it('does not broadcast a stale generated title after a manual title is observed', async () => {
    serve([idle]);
    const result = await open();
    await settle(2_000);
    const held = hold('row');
    await settle(2_000);
    serve([{ ...idle, title: 'My name', title_source: 'manual' }]);
    await settle(1_000);
    expect(result.current.job?.title).toBe('My name');
    const changed = vi.fn();
    const unsubscribe = onAgentSessionsChanged(changed);
    await held.release(() => ({
      ...idle,
      title: 'Old generated name',
      title_source: 'generated',
    }));
    expect(result.current.job?.title).toBe('My name');
    expect(changed).not.toHaveBeenCalled();
    unsubscribe();
  });
  it('does not carry a resolved title into a different conversation', async () => {
    const other = runningTurn(1, {
      ...UNNAMED,
      id: 'other',
      thread_id: 'elsewhere',
      title: 'Fix login',
    });
    serve([{ ...initial, title: 'Export CSV', title_source: 'generated' }, other]);
    const { result, rerender } = renderHook(({ id }) => useAgentJob(id), {
      initialProps: { id: initial.id },
    });
    await settle();
    rerender({ id: 'other' });
    await settle();
    expect(result.current.job?.title).toBe('Fix login');
  });
  it.each([
    { title: initial.title, title_source: 'fallback' },
    { title: '⏳ The model is starting up — this t… (fork)', title_source: 'inherited' },
  ] as const)('refreshes a delayed recovery on a later turn: $title_source', async (title) => {
    const followup = { ...initial, ...title, turn_no: 2 };
    serve([followup]);
    const result = await open();
    await settle(60_000);
    expect(result.current.job?.title).toBe(title.title);
    serve([{ ...followup, title: 'Name SPRUCE_8462 export function', title_source: 'generated' }]);
    await settle(2_000);
    expect(result.current.job?.title).toBe('Name SPRUCE_8462 export function');
    const reads = asked('row').length;
    await settle(180_000);
    expect(asked('row')).toHaveLength(reads);
  });
  it('does not poll a stable manual title', async () => {
    serve([{ ...initial, title: '⏳ The model is starting up — this t…', title_source: 'manual' }]);
    await open();
    await settle(180_000);
    expect(asked('row')).toHaveLength(1);
  });
  it('ignores a pending automatic-title lookup when the user renames the task', async () => {
    const result = await open();
    const held = hold('row');
    await settle(2_000);
    serve([{ ...initial, title: 'My chosen name', title_source: 'manual' }]);
    act(() =>
      announceAgentSessionsChanged({ threadIds: [initial.thread_id], title: 'My chosen name' }),
    );
    await settle();
    expect(result.current.job?.title).toBe('My chosen name');
    await held.release(() => ({
      ...initial,
      title: 'Generated title',
      title_source: 'generated',
    }));
    expect(result.current.job?.title).toBe('My chosen name');
  });
});
