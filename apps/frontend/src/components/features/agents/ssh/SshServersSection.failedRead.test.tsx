// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import {
  createSshServer,
  deleteSshServer,
  listSshServers,
  scanSshServer,
} from '@/lib/api/sshServers';
import { held, press } from '@/test/heldRequest';
import { sshServer } from '@/test/sshServers';
import { SshServersSection } from './SshServersSection';

const session = vi.hoisted(() => ({ account: 'alice' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useSignedInAccount: () => session.account,
}));
vi.mock('@/lib/api/sshServers', () => ({
  listSshServers: vi.fn(),
  createSshServer: vi.fn(),
  updateSshServer: vi.fn(),
  scanSshServer: vi.fn(),
  verifySshServer: vi.fn(),
  rotateSshServerKey: vi.fn(),
  deleteSshServer: vi.fn(),
}));

type Listed = Awaited<ReturnType<typeof listSshServers>>;

const gpu = sshServer({ id: 'srv-gpu', name: 'gpu', status: 'ready' });
const added = sshServer({ id: 'srv-db', name: 'db', address: 'db.example.org', status: 'ready' });

beforeEach(() => {
  session.account = 'alice';
  clearAccountResources();
  vi.mocked(listSshServers).mockRejectedValue(new Error('SSH servers are unavailable.'));
  vi.mocked(createSshServer).mockResolvedValue(added);
  vi.mocked(deleteSshServer).mockResolvedValue(undefined);
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

/** A visit that lists `gpu`, and the next one, whose read fails. */
async function openedAgain() {
  vi.mocked(listSshServers).mockResolvedValueOnce({ configured: true, servers: [gpu] });
  const first = render(<SshServersSection />);
  await screen.findByText('gpu');
  first.unmount();
  const view = render(<SshServersSection />);
  await screen.findByRole('alert');
  return view;
}

const retry = () => screen.getByRole('button', { name: 'Retry' });

async function retryAndFail() {
  press(retry());
  await waitFor(() => expect(retry()).toHaveAttribute('aria-disabled', 'false'));
}

async function addServer() {
  press(screen.getByRole('button', { name: 'Add server' }));
  for (const [field, value] of [
    [/Name/, 'db'],
    [/Address/, 'db.example.org'],
    [/Username/, 'ubuntu'],
  ] as const) {
    fireEvent.change(screen.getByRole('textbox', { name: field }), { target: { value } });
  }
  press(screen.getByRole('button', { name: 'Save' }));
  const check = await screen.findByRole('dialog', { name: /Check/ });
  fireEvent.keyDown(check, { key: 'Escape' });
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
}

async function deleteServer(name: string) {
  press(screen.getByRole('button', { name: `Manage ${name}` }));
  press(screen.getByRole('menuitem', { name: 'Delete' }));
  press(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(`${name} deleted.`));
}

it('lists a server added after the others could not be read, and reads nothing more', async () => {
  render(<SshServersSection />);
  await screen.findByRole('alert');
  await addServer();
  expect(screen.getByRole('button', { name: 'Manage db' })).toBeInTheDocument();
  // The others are still missing, and the page still says so.
  expect(screen.getByRole('alert')).toHaveTextContent('SSH servers are unavailable.');
  expect(listSshServers).toHaveBeenCalledTimes(1);
});

it('keeps the notice and Retry over the servers it has when one is added', async () => {
  await openedAgain();
  await addServer();
  expect(screen.getByRole('button', { name: 'Manage gpu' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Manage db' })).toBeInTheDocument();
  expect(screen.getByRole('alert')).toHaveTextContent('SSH servers are unavailable.');
  expect(retry()).toHaveAttribute('aria-disabled', 'false');
  expect(listSshServers).toHaveBeenCalledTimes(2);
});

it('says that there are no servers once the only one is deleted after a failed Retry', async () => {
  await openedAgain();
  await retryAndFail();
  await deleteServer('gpu');
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText('No servers yet.')).toBeInTheDocument();
  expect(listSshServers).toHaveBeenCalledTimes(3);
});

it('does not wait for a Retry that a delete has overtaken, nor show its answer', async () => {
  await openedAgain();
  await retryAndFail();
  const reading = held<Listed>();
  vi.mocked(listSshServers).mockReturnValueOnce(reading.promise);
  press(retry());
  await deleteServer('gpu');
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText('No servers yet.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Add server' })).toBeEnabled();
  await reading.answer({ configured: true, servers: [gpu] });
  expect(screen.queryByText('gpu')).toBeNull();
  expect(screen.getByRole('button', { name: 'Add server' })).toHaveFocus();
  expect(listSshServers).toHaveBeenCalledTimes(4);
});

it('says why Retry failed, and no longer why a delete was refused before it', async () => {
  vi.mocked(listSshServers).mockResolvedValueOnce({ configured: true, servers: [gpu] });
  vi.mocked(deleteSshServer).mockRejectedValue(new Error('The server is in use.'));
  render(<SshServersSection />);
  await screen.findByText('gpu');
  press(screen.getByRole('button', { name: 'Manage gpu' }));
  press(screen.getByRole('menuitem', { name: 'Delete' }));
  press(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('The server is in use.');
  await retryAndFail();
  expect(screen.getByRole('alert')).toHaveTextContent('SSH servers are unavailable.');
});

it('sends a read of its own on Retry while the first one is still out', async () => {
  vi.mocked(listSshServers).mockResolvedValueOnce({ configured: true, servers: [gpu] });
  const first = render(<SshServersSection />);
  await screen.findByText('gpu');
  first.unmount();
  const [stalled, fresh] = [held<Listed>(), held<Listed>()];
  vi.mocked(listSshServers).mockReturnValueOnce(stalled.promise).mockReturnValueOnce(fresh.promise);
  vi.mocked(deleteSshServer).mockRejectedValue(new Error('The server is in use.'));
  render(<SshServersSection />);
  press(screen.getByRole('button', { name: 'Manage gpu' }));
  press(screen.getByRole('menuitem', { name: 'Delete' }));
  press(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete' }));
  await screen.findByRole('alert');
  press(retry());
  await waitFor(() => expect(listSshServers).toHaveBeenCalledTimes(3));
  await fresh.answer({ configured: true, servers: [added] });
  expect(screen.queryByRole('alert')).toBeNull();
  await stalled.answer({ configured: true, servers: [gpu] });
  expect(screen.getByText('db')).toBeInTheDocument();
  expect(screen.queryByText('gpu')).toBeNull();
});

it('says a failed read of the next account after an action in the one before', async () => {
  const view = await openedAgain();
  await deleteServer('gpu');
  expect(screen.queryByRole('alert')).toBeNull();
  session.account = 'bob';
  vi.mocked(listSshServers).mockRejectedValue(new Error('No servers for now.'));
  view.rerender(<SshServersSection />);
  expect(await screen.findByRole('alert')).toHaveTextContent('No servers for now.');
});

it('does not open with the servers from before a check when they could not be read after it', async () => {
  const view = await openedAgain();
  vi.mocked(scanSshServer).mockRejectedValue(new Error('No answer from the server.'));
  press(screen.getByRole('button', { name: 'Check connection gpu' }));
  press(screen.getByRole('button', { name: 'Read host key' }));
  await waitFor(() => expect(listSshServers).toHaveBeenCalledTimes(3));
  await act(async () => {});
  view.unmount();
  vi.mocked(listSshServers).mockReturnValueOnce(new Promise(() => undefined));
  render(<SshServersSection />);
  expect(screen.queryByText('gpu')).toBeNull();
});
