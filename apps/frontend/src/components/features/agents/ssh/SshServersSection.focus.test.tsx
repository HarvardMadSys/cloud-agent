// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  deleteSshServer,
  listSshServers,
  rotateSshServerKey,
  type SshServerApi,
} from '@/lib/api/sshServers';
import { SshConnectionsView } from '@/components/features/settings/SshConnectionsView';
import { SshServersSection } from './SshServersSection';

// A server's buttons keep focus while they work. When the one pressed goes,
// focus goes where the owner was: Delete asks in place, with focus on its
// Cancel; Cancel gives it back to Manage; once a server is deleted, the next
// server's first button has it, else the one before's, else Add server. A
// browser takes focus from a disabled button, and from one removed. So an
// alert's Retry waits, with the alert, while the servers are read again: read,
// the page's heading takes focus; refused, the alert says so again.

vi.mock('@/lib/api/sshServers', () => ({
  listSshServers: vi.fn(),
  createSshServer: vi.fn(),
  updateSshServer: vi.fn(),
  scanSshServer: vi.fn(),
  verifySshServer: vi.fn(),
  rotateSshServerKey: vi.fn(),
  deleteSshServer: vi.fn(),
}));

function server(name: string, overrides: Partial<SshServerApi> = {}): SshServerApi {
  return {
    id: `srv-${name}`,
    name,
    description: '',
    address: `${name}.example.org`,
    port: 22,
    username: 'ubuntu',
    status: 'ready',
    pinned_address: null,
    host_key: null,
    scan: null,
    public_key: `ssh-ed25519 AAAAkey cloud-agent:${name}`,
    install_command: "printf '%s\\n' 'ssh-ed25519 AAAAkey' >> ~/.ssh/authorized_keys",
    pending_public_key: null,
    pending_install_command: null,
    last_check_at: null,
    last_check_error: null,
    last_check_message: null,
    revision: 1,
    created_at: '2026-10-15T00:00:00Z',
    updated_at: '2026-10-15T00:00:00Z',
    ...overrides,
  };
}

/** A request held open until the test answers it. */
function held<T>() {
  let answer!: (value: T) => void;
  let refuse!: (cause: unknown) => void;
  const promise = new Promise<T>((resolve, reject) => {
    answer = resolve;
    refuse = reject;
  });
  return {
    promise,
    answer: (value: T) => act(async () => answer(value)),
    refuse: (cause: unknown) => act(async () => refuse(cause)),
  };
}

async function show(...servers: SshServerApi[]) {
  vi.mocked(listSshServers).mockResolvedValue({ configured: true, servers });
  render(<SshServersSection />);
  await screen.findByRole('button', { name: `Manage ${servers[0].name}` });
}

/** Press as a keyboard user would: it has focus, and it is clicked. */
function press(control: HTMLElement) {
  control.focus();
  fireEvent.click(control);
}

/** Chooses Delete from a server's Manage menu; answers the question it asks. */
function askToDelete(name: string) {
  press(screen.getByRole('button', { name: `Manage ${name}` }));
  press(screen.getByRole('menuitem', { name: 'Delete' }));
  return screen.getByRole('group', { name: new RegExp(`^Delete ${name}\\?`) });
}

beforeEach(() => {
  vi.clearAllMocks();
});
afterEach(cleanup);

it('asks in place with focus on Cancel, and gives it back to Manage when Cancel is pressed', async () => {
  await show(server('gpu'));
  const question = askToDelete('gpu');
  const cancel = within(question).getByRole('button', { name: 'Cancel' });
  expect(cancel).toHaveFocus();
  press(cancel);
  expect(screen.queryByRole('group')).toBeNull();
  expect(screen.getByRole('button', { name: 'Manage gpu' })).toHaveFocus();
  expect(deleteSshServer).not.toHaveBeenCalled();
});

it('keeps focus on Delete while the server is deleted, then gives it to the next server, else the one before, else Add server', async () => {
  await show(server('gpu'), server('db'), server('web'));
  const deleting = held<void>();
  vi.mocked(deleteSshServer).mockReturnValueOnce(deleting.promise);
  const remove = within(askToDelete('db')).getByRole('button', { name: 'Delete' });
  press(remove);
  expect(remove).toHaveAttribute('aria-disabled', 'true');
  expect(remove).toBeEnabled();
  expect(remove).toHaveFocus();
  fireEvent.click(remove);
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(deleteSshServer).toHaveBeenCalledTimes(1);
  expect(remove).toHaveFocus();
  await deleting.answer(undefined);
  expect(screen.getByRole('status')).toHaveTextContent('db deleted.');
  expect(screen.getByRole('button', { name: 'Check connection web' })).toHaveFocus();

  vi.mocked(deleteSshServer).mockResolvedValue(undefined);
  const deleted = async (name: string) => {
    press(within(askToDelete(name)).getByRole('button', { name: 'Delete' }));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: `Manage ${name}` })).toBeNull(),
    );
  };
  await deleted('web');
  expect(screen.getByRole('button', { name: 'Check connection gpu' })).toHaveFocus();
  await deleted('gpu');
  expect(screen.getByRole('button', { name: 'Add server' })).toHaveFocus();
});

it('gives focus back to Manage when a delete is refused and its question closes', async () => {
  await show(server('gpu'));
  const deleting = held<void>();
  vi.mocked(deleteSshServer).mockReturnValueOnce(deleting.promise);
  press(within(askToDelete('gpu')).getByRole('button', { name: 'Delete' }));
  await deleting.refuse(new Error('The server could not be deleted.'));
  expect(screen.getByRole('alert')).toHaveTextContent('The server could not be deleted.');
  expect(screen.queryByRole('group')).toBeNull();
  expect(screen.getByRole('button', { name: 'Manage gpu' })).toHaveFocus();
});

it('keeps Check connection in reach while the server’s key is changed, and a press then opens nothing', async () => {
  await show(server('gpu'));
  const rotating = held<SshServerApi>();
  vi.mocked(rotateSshServerKey).mockReturnValueOnce(rotating.promise);
  press(screen.getByRole('button', { name: 'Manage gpu' }));
  press(screen.getByRole('menuitem', { name: 'New key' }));
  expect(rotateSshServerKey).toHaveBeenCalledTimes(1);
  const check = screen.getByRole('button', { name: 'Check connection gpu' });
  press(check);
  expect(check).toHaveAttribute('aria-disabled', 'true');
  expect(check).toHaveFocus();
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('keeps the alert and its Retry while the servers are read again, then gives focus to the page’s heading', async () => {
  vi.mocked(listSshServers).mockRejectedValueOnce(new Error('SSH servers are unavailable.'));
  render(<SshConnectionsView />);
  const alert = await screen.findByRole('alert');
  const reading = held<{ configured: boolean; servers: SshServerApi[] }>();
  vi.mocked(listSshServers).mockReturnValueOnce(reading.promise);
  const retry = within(alert).getByRole('button', { name: 'Retry' });
  press(retry);
  expect(listSshServers).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('alert')).toHaveTextContent('SSH servers are unavailable.');
  expect(retry).toHaveAttribute('aria-disabled', 'true');
  expect(retry).toBeEnabled();
  expect(retry).toHaveFocus();
  fireEvent.click(retry);
  expect(listSshServers).toHaveBeenCalledTimes(2);

  await reading.answer({ configured: true, servers: [server('gpu')] });
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  expect(screen.getByRole('button', { name: 'Manage gpu' })).toBeInTheDocument();
  expect(screen.getByRole('heading', { level: 1, name: 'SSH connections' })).toHaveFocus();
});

it('says a failed read again, with focus still on Retry, when the servers still cannot be read', async () => {
  vi.mocked(listSshServers).mockRejectedValue(new Error('SSH servers are unavailable.'));
  render(<SshConnectionsView />);
  const alert = await screen.findByRole('alert');
  const said = within(alert).getByText('SSH servers are unavailable.');
  const retry = within(alert).getByRole('button', { name: 'Retry' });
  press(retry);
  await waitFor(() => expect(retry).toHaveAttribute('aria-disabled', 'false'));
  expect(listSshServers).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('alert')).toBe(alert);
  // Put there anew, to be said again in the same words.
  expect(within(alert).getByText('SSH servers are unavailable.')).not.toBe(said);
  expect(retry).toHaveFocus();
});
