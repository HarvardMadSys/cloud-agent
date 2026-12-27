// @vitest-environment jsdom
import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AgentConfigApi } from '@/lib/api/agents/config';
import { getSubscriptionState } from '@/lib/api/subscriptionLogins';
import { agentConfig } from '@/test/connectionConfig';
import { planSignIn, useSubscriptionPlanState } from './planSignIn';

vi.mock('@/lib/api/subscriptionLogins', () => ({ getSubscriptionState: vi.fn() }));

/** Codex on the owner's ChatGPT plan, whose sign-in this deployment keeps. */
function codexPlan(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    runtimes: ['claude-code', 'codex'],
    kept_sign_in_runtimes: ['codex', 'grok', 'muse'],
    subscription_sources: [
      {
        id: 'sub_codex',
        name: 'ChatGPT',
        agent: 'Codex',
        models: ['gpt-6'],
        model_runtimes: { 'gpt-6': ['codex'] },
        model_efforts: {},
      },
    ],
    ...overrides,
  });
}

const KEPT = {
  runtime: 'codex',
  agent: 'Codex',
  account: 'ChatGPT',
};

beforeEach(() => {
  vi.mocked(getSubscriptionState)
    .mockReset()
    .mockResolvedValue({ kept: [KEPT], snapshots: [] });
});
afterEach(() => vi.clearAllMocks());

describe('where a plan’s sign-in stands before a task starts', () => {
  it('reads it from what is kept, for an agent whose sign-in is kept at all', () => {
    const config = codexPlan();
    expect(planSignIn(config, 'codex', new Set(['codex']))).toBe('kept');
    expect(planSignIn(config, 'codex', new Set())).toBe('once');
    expect(planSignIn(config, 'codex', null)).toBe('unknown');
    // Claude Code's sign-in is never kept: every task asks, whatever was read.
    expect(planSignIn(config, 'claude-code', new Set(['claude-code']))).toBe('each');
  });

  it('reads the kept sign-ins once for one config, however many controls ask', async () => {
    const config = codexPlan();
    const first = renderHook(() => useSubscriptionPlanState(config, 'alice').kept);
    const second = renderHook(() => useSubscriptionPlanState(config, 'alice').kept);
    await waitFor(() => expect(first.result.current).toEqual(new Set(['codex'])));
    await waitFor(() => expect(second.result.current).toEqual(new Set(['codex'])));
    expect(getSubscriptionState).toHaveBeenCalledTimes(1);
    // A config read again reads them again.
    const reread = codexPlan();
    const again = renderHook(() => useSubscriptionPlanState(reread, 'alice').kept);
    await waitFor(() => expect(again.result.current).toEqual(new Set(['codex'])));
    expect(getSubscriptionState).toHaveBeenCalledTimes(2);
  });

  it('asks nothing where no plan on offer would start with a kept sign-in', async () => {
    const claudeOnly = codexPlan({
      subscription_sources: [
        {
          id: 'sub_claude-code',
          name: 'Claude',
          agent: 'Claude Code',
          models: ['opus'],
          model_runtimes: { opus: ['claude-code'] },
          model_efforts: {},
        },
      ],
    });
    const { result } = renderHook(() => useSubscriptionPlanState(claudeOnly, 'alice').kept);
    const none = renderHook(() => useSubscriptionPlanState(null, 'alice').kept);
    expect(result.current).toBeNull();
    expect(none.result.current).toBeNull();
    await Promise.resolve();
    expect(getSubscriptionState).not.toHaveBeenCalled();
  });

  it('claims nothing when the kept sign-ins cannot be read', async () => {
    vi.mocked(getSubscriptionState).mockRejectedValue(new Error('offline'));
    const config = codexPlan();
    const { result } = renderHook(() => useSubscriptionPlanState(config, 'alice').kept);
    await waitFor(() => expect(getSubscriptionState).toHaveBeenCalledTimes(1));
    await Promise.resolve();
    expect(result.current).toBeNull();
  });
});
