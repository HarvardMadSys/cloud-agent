// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { sayNo, sayYesTwice } from '@/test/dialogs';
import AdminServersPage from './page';
import { answerPool, host, mocked, pool, resetCalls } from './poolTestFixtures';

// Setup notices have their own tests; this page uses a configured deployment.
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));

vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));

vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const ASKS =
  'Forget the management record for runner-a? This leaves the machine and its files intact. Retained sandboxes, ' +
  'running work, placement references, or managed cloud resources block this action.';

async function askToForget() {
  const removed = pool([host({ status: 'disabled' })]);
  answerPool(removed);
  mocked.forget.mockResolvedValue(removed);
  render(<AdminServersPage />);
  fireEvent.click(await screen.findByText('Unavailable servers and removed Host records'));
  fireEvent.click(await screen.findByRole('button', { name: 'Forget runner-a' }));
  const dialog = await screen.findByRole('dialog', { name: 'Forget server' });
  expect(dialog).toHaveTextContent(ASKS);
  expect(dialog).toHaveAttribute('lang', 'en');
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
}

beforeEach(resetCalls);
afterEach(cleanup);

describe('forgetting a removed server', () => {
  it('sends nothing after a no', async () => {
    await askToForget();
    sayNo();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    await act(async () => {});
    expect(mocked.forget).not.toHaveBeenCalled();
  });

  it('is sent once after a yes', async () => {
    await askToForget();
    expect(mocked.forget).not.toHaveBeenCalled();
    sayYesTwice();
    await waitFor(() => expect(mocked.forget).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(mocked.forget).toHaveBeenCalledTimes(1);
    expect(mocked.forget).toHaveBeenLastCalledWith('runner-a');
  });
});
