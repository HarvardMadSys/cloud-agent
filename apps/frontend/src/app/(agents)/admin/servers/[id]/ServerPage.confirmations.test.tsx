// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { sayNo, sayYesTwice } from '@/test/dialogs';
import { APIError } from '@/lib/utils/errors';

import { answerPool, host, mocked, pool, resetCalls } from '../poolTestFixtures';
import { chooseAction, openServer } from './serverPageTestFixtures';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

beforeEach(resetCalls);
afterEach(cleanup);

interface Case {
  name: string;
  host: Record<string, unknown>;
  item: string;
  title: string;
  asks: string;
  /** How often the removal's own request went out before the question, and what a yes sends. */
  before: number;
  arguments: unknown[];
}

const CASES: Case[] = [
  {
    name: 'removing a server whose sandboxes cannot move',
    host: {},
    item: 'Remove server',
    title: 'Remove server',
    asks: 'Removing it anyway leaves them on it, and their chats cannot continue until it returns. Remove anyway?',
    before: 1,
    arguments: ['runner-a', false, true],
  },
  {
    name: 'removing a busy server now',
    host: { status: 'draining', removal_pending: true, slots_used: 2, sandboxes_left: 1 },
    item: 'Remove now',
    title: 'Remove server now',
    asks:
      'runner-a is still running 2 turns or environment runs and holds 1 sandbox not yet moved. Removing it now ' +
      'ends the turns: their leases expire now, and the work is requeued once, or a chat whose turn may already have ' +
      'run is marked lost. Environment tests and prebuilds fail. Sandboxes not yet moved stay on it. Remove now?',
    before: 0,
    arguments: ['runner-a', true],
  },
];

async function ask({ host: state, item, title, asks }: Case) {
  answerPool(pool([host(state)]));
  mocked.remove.mockImplementation(async (_name: string, _force: boolean, anyway?: boolean) => {
    if (state.status || anyway) return pool([host(state)]);
    throw new APIError('no_move_target', 'No other server can take the sandboxes', 409);
  });
  openServer();
  await chooseAction(item);
  const dialog = await screen.findByRole('dialog', { name: title });
  expect(dialog).toHaveTextContent(asks);
  expect(dialog).toHaveAttribute('lang', 'en');
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
}

describe.each(CASES)('$name', (asked) => {
  it('sends nothing after a no', async () => {
    await ask(asked);
    sayNo();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await act(async () => {});
    expect(mocked.remove).toHaveBeenCalledTimes(asked.before);
  });

  it('is sent once after a yes', async () => {
    await ask(asked);
    expect(mocked.remove).toHaveBeenCalledTimes(asked.before);
    sayYesTwice();
    await waitFor(() => expect(mocked.remove).toHaveBeenCalledTimes(asked.before + 1));
    await act(async () => {});
    expect(mocked.remove).toHaveBeenCalledTimes(asked.before + 1);
    expect(mocked.remove).toHaveBeenLastCalledWith(...asked.arguments);
  });
});
