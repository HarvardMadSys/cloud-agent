// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { deleteSshServer, listSshServers } from '@/lib/api/sshServers';
import { deferred } from '@/test/deferred';
import { sshServer } from '@/test/sshServers';
import { SshServersSection } from './SshServersSection';

vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'alice' }));
vi.mock('@/lib/api/sshServers', () => ({ listSshServers: vi.fn(), deleteSshServer: vi.fn() }));

type Listed = Awaited<ReturnType<typeof listSshServers>>;

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('opens with the last servers, and one deleted since is not brought back', async () => {
  const listed: Listed = { configured: true, servers: [sshServer({ status: 'ready' })] };
  const { name } = listed.servers[0];
  vi.mocked(listSshServers).mockResolvedValueOnce(listed);
  const first = render(<SshServersSection />);
  await screen.findByText(name);
  first.unmount();

  const behind = deferred<Listed>();
  vi.mocked(listSshServers).mockReturnValueOnce(behind.promise);
  vi.mocked(deleteSshServer).mockResolvedValue(undefined);
  const second = render(<SshServersSection />);
  expect(screen.getByText(name)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Add server' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: `Manage ${name}` }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(screen.queryByText(name)).not.toBeInTheDocument());
  await act(async () => behind.resolve(listed));
  expect(screen.queryByText(name)).not.toBeInTheDocument();
  second.unmount();

  // Nor by the next visit.
  vi.mocked(listSshServers).mockReturnValueOnce(new Promise(() => undefined));
  render(<SshServersSection />);
  expect(screen.queryByText(name)).not.toBeInTheDocument();
});
