import { expect, it, vi } from 'vitest';
import { fetchWithAuth } from './client';
import { testMcpConnection } from './mcp';

vi.mock('./client', async (original) => ({
  ...(await original<typeof import('./client')>()),
  fetchWithAuth: vi.fn(),
}));

it('tests one server at a time, in the order asked for, and goes on after a refusal', async () => {
  const answers: ((response: Response) => void)[] = [];
  vi.mocked(fetchWithAuth).mockImplementation(
    () => new Promise((resolve) => void answers.push(resolve)),
  );
  const sent = () => vi.mocked(fetchWithAuth).mock.calls.map(([path]) => path);
  const path = (id: number) => `/v1/agent/mcp/connections/${id}/test`;

  const [wiki, tracker] = [3, 4].map((id) => testMcpConnection(id));
  await vi.waitFor(() => expect(sent()).toEqual([path(3)]));

  answers[0](new Response('{}', { status: 502 }));
  await expect(wiki).rejects.toThrow();
  await vi.waitFor(() => expect(sent()).toEqual([path(3), path(4)]));

  answers[1](new Response('{"ok":true}'));
  await expect(tracker).resolves.toEqual({ ok: true });
});
