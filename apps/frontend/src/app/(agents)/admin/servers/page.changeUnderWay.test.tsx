// @vitest-environment jsdom
// Servers opened while a change of another admin page is still being sent.
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

import { getAgentRunnerHosts, type AgentRunnerHostPool } from '@/lib/api/admin';
import { runnerPool } from '@/test/runnerPool';

import { changeUnderWay } from '../changeUnderWay';
import AdminServersPage from './page';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: () => new Promise(() => {}),
}));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({
    state: {
      user: { agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] } },
    },
  }),
}));
vi.mock('@/lib/api/admin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(),
}));
vi.mock('../hosts/ComputeResources', () => ({
  default: (props: { banners?: ReactNode; footer?: ReactNode; hostsPending: boolean }) => (
    <section aria-label="Servers">
      {props.hostsPending ? 'Servers are being read' : 'Servers were read'}
      {props.banners}
      {props.footer}
    </section>
  ),
}));
afterEach(cleanup);

it.each<[string, () => Promise<AgentRunnerHostPool>, boolean]>([
  ['shows the servers', () => Promise.resolve(runnerPool()), false],
  ['says why it cannot', () => Promise.reject(new Error('Out of reach')), true],
])('%s, and stops waiting, once the change has ended', async (_what, answer, failed) => {
  vi.mocked(getAgentRunnerHosts).mockReset().mockImplementation(answer);
  const end = changeUnderWay();
  render(<AdminServersPage />);
  expect(screen.getByText('Servers are being read')).toBeInTheDocument();
  await act(async () => end());
  await waitFor(() => expect(screen.getByText('Servers were read')).toBeInTheDocument());
  if (failed) expect(screen.getByText('Out of reach')).toBeInTheDocument();
  else expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
