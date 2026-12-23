import { afterEach, expect, it, vi } from 'vitest';
import * as client from '../client';
import { APIError } from '@/lib/utils/errors';
import { disconnectAgentIntegration, disconnectGitHubAccount } from './integrations';

afterEach(() => {
  vi.restoreAllMocks();
});

it.each([
  ['GitHub', () => disconnectGitHubAccount()],
  ['a GitLab account', () => disconnectAgentIntegration('gitlab', '7')],
])("gives the client's words when disconnecting %s did not get its turn", async (_, disconnect) => {
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    Response.json(
      { detail: { error: { type: 'source_control_busy', message: 'Still in progress.' } } },
      { status: 503 },
    ),
  );
  const cause: unknown = await disconnect().catch((error: unknown) => error);
  expect(cause).toBeInstanceOf(APIError);
  expect(cause).toMatchObject({
    code: 'source_control_busy',
    wording: 'integrations.refused.busy',
  });
});
