import { beforeEach, describe, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { deferred } from '@/test/deferred';
import { preloadSettings } from './settingsPreload';
import {
  authOptions,
  memoryScope,
  ownAccount,
  ownTeams,
  sshServers,
  teamDetails,
} from './settingsReads';

type Sent = { path: string; answer: (body: unknown, status?: number) => void };
/** The requests sent, each held until it is answered. */
let sent: Sent[] = [];
beforeEach(() => {
  sent = [];
  vi.stubGlobal('fetch', (input: string) => {
    const response = deferred<Response>();
    sent.push({
      path: new URL(input, 'http://app').pathname,
      answer: (body, status = 200) => response.resolve(Response.json(body, { status })),
    });
    return response.promise;
  });
});

const ANSWERS: Record<string, unknown> = {
  '/memories/projects': { projects: ['alice/api', 'alice/web'] },
  '/model-connections/kept-models': { offers: [] },
  '/subscription-logins': { kept: [] },
  '/skills': { skills: [] },
  '/teams': { teams: [{ id: 'team-1', role: 'owner' }] },
  '/team-join-requests': { requests: [] },
  '/teams/team-1/members': { members: [] },
  '/teams/team-1/invitations': { invitations: [] },
  '/teams/team-1/join-requests': { requests: [] },
};

/** Answers each request as it comes, until none is sent any more. The most there were at once. */
async function answerAll(status = 200) {
  let most = 0;
  for (let done = 0; done < sent.length; done += 1) {
    most = Math.max(most, sent.length - done);
    const { path, answer } = sent[done];
    answer(Object.entries(ANSWERS).find(([end]) => path.endsWith(end))?.[1] ?? {}, status);
    await new Promise((resolve) => setTimeout(resolve));
  }
  return most;
}
const asked = (path: string) => sent.filter((request) => request.path.endsWith(path)).length;

describe('reading the settings pages ahead', () => {
  it('sends three at a time, and what the first answers lead to', async () => {
    preloadSettings('alice');
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    const most = await answerAll();
    // The teams page's reads are up to three requests each.
    expect(most).toBeLessThanOrEqual(5);
    expect(memoryScope.last('alice', 'alice/api')).not.toBeNull();
    expect(memoryScope.last('alice', 'alice/web')).toBeNull();
    expect(ownTeams.last('alice')?.teams).toHaveLength(1);
    expect(teamDetails.last('alice', 'team-1', true)).toEqual({
      members: [],
      requests: [],
      invitations: [],
    });
    expect(asked('/usage/context')).toBe(0);
  });

  it('does not read again what is kept', async () => {
    sshServers.keep('alice', { configured: true, servers: [] });
    preloadSettings('alice');
    await vi.waitFor(() => expect(sent.length).toBeGreaterThan(0));
    await answerAll();
    expect(asked('/ssh-servers')).toBe(0);
    expect(asked('/environments')).toBe(1);
  });

  it('goes on past a read that fails, and keeps nothing of it', async () => {
    preloadSettings('alice');
    await vi.waitFor(() => expect(sent.length).toBeGreaterThan(0));
    await answerAll(503);
    expect(asked('/integrations')).toBe(1);
    expect(sshServers.last('alice')).toBeNull();
  });

  it('sends no more once it is stopped', async () => {
    const stop = preloadSettings('alice');
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    stop();
    await answerAll();
    expect(sent).toHaveLength(3);
  });

  it('leaves nothing of one session to the next', async () => {
    const stop = preloadSettings('alice');
    await vi.waitFor(() => expect(sent).toHaveLength(3));
    stop();
    clearAccountResources();
    await answerAll();
    expect(sent).toHaveLength(3);
    expect(ownAccount.last('alice')).toBeNull();
    expect(authOptions.last('alice')).toBeNull();
    preloadSettings('alice');
    await vi.waitFor(() => expect(sent).toHaveLength(6));
  });
});
