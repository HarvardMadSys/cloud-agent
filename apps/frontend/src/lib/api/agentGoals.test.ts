import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { loadDictionary, translate } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';

import { resumeAgentGoal, setAgentGoal } from './agents/goals';
import * as client from './client';

beforeAll(() => loadDictionary('zh-CN'));
afterEach(() => vi.restoreAllMocks());

describe('a goal the agent does not take', () => {
  it.each([
    ['set', () => setAgentGoal('thread_1', { goal: { objective: 'ship it' } })],
    ['resumed', () => resumeAgentGoal('thread_1')],
  ])('is refused in the words of the page when it is %s', async (_, write) => {
    vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: {
            error: { type: 'goal_unsupported', message: 'This agent cannot report progress.' },
          },
        }),
        { status: 400, headers: { 'Content-Type': 'application/json' } },
      ),
    );

    const refusal = await write().catch((cause: unknown) => cause);

    expect(refusal).toBeInstanceOf(APIError);
    const { wording } = refusal as APIError;
    expect(wording && translate('zh-CN', wording)).toBe('这个 Agent 无法上报目标进展。');
  });
});
