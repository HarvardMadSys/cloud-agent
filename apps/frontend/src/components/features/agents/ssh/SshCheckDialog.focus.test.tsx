// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { scanSshServer, verifySshServer, type SshServerApi } from '@/lib/api/sshServers';
import { SshCheckDialog } from './SshCheckDialog';

// Read host key, Confirm and test login, and Test the new key keep focus while
// their step runs, and a press then sends nothing more: a browser takes focus
// from a disabled button. Once the check passes, its Close takes focus.

vi.mock('@/lib/api/sshServers', () => ({
  scanSshServer: vi.fn(),
  verifySshServer: vi.fn(),
}));

const FINGERPRINT = 'SHA256:abcdefghijklmnop';
const SCAN = {
  address: '93.184.216.34',
  host_keys: [{ type: 'ssh-ed25519', fingerprint: FINGERPRINT }],
};

function server(overrides: Partial<SshServerApi> = {}): SshServerApi {
  return {
    id: 'srv-1',
    name: 'gpu',
    description: '',
    address: 'gpu.example.org',
    port: 22,
    username: 'ubuntu',
    status: 'pending',
    pinned_address: null,
    host_key: null,
    scan: null,
    public_key: 'ssh-ed25519 AAAAkey cloud-agent:gpu-srv1',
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
function held() {
  let answer!: (value: SshServerApi) => void;
  let refuse!: (cause: unknown) => void;
  const promise = new Promise<SshServerApi>((resolve, reject) => {
    answer = resolve;
    refuse = reject;
  });
  return {
    promise,
    answer: (value: SshServerApi) => act(async () => answer(value)),
    refuse: (cause: unknown) => act(async () => refuse(cause)),
  };
}

function open(checked: SshServerApi) {
  render(
    <SshCheckDialog
      server={checked}
      onClose={vi.fn()}
      onChanged={vi.fn()}
      refresh={async () => undefined}
    />,
  );
}

/** Press as a keyboard user would: it has focus, and it is clicked. */
function press(control: HTMLElement) {
  act(() => control.focus());
  fireEvent.click(control);
}

/** The pressed button keeps focus while its step runs, and a press sends nothing more. */
function waits(button: HTMLElement, request: (...args: never[]) => unknown) {
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(button).toBeEnabled();
  expect(button).toHaveFocus();
  fireEvent.click(button);
  expect(request).toHaveBeenCalledTimes(1);
}

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('keeps focus on Read host key while the host key is read, and after', async () => {
  const scanning = held();
  vi.mocked(scanSshServer).mockReturnValueOnce(scanning.promise);
  open(server());
  const read = screen.getByRole('button', { name: 'Read host key' });
  press(read);
  expect(read).toHaveTextContent('Reading…');
  waits(read, scanSshServer);

  await scanning.answer(server({ revision: 2, scan: SCAN }));
  expect(screen.getByText(FINGERPRINT)).toBeInTheDocument();
  expect(read).toHaveTextContent('Read host key');
  expect(read).toHaveAttribute('aria-disabled', 'false');
  expect(read).toHaveFocus();
});

it('keeps focus on Confirm and test login while the login is tried, and once it is refused', async () => {
  const verifying = held();
  vi.mocked(verifySshServer).mockReturnValueOnce(verifying.promise);
  open(server({ revision: 2, scan: SCAN }));
  const confirm = screen.getByRole('button', { name: 'Confirm and test login' });
  press(confirm);
  expect(confirm).toHaveTextContent('Logging in…');
  waits(confirm, verifySshServer);

  await verifying.refuse(new Error('The login was refused.'));
  expect(await screen.findByRole('alert')).toHaveTextContent('The login was refused.');
  await waitFor(() => expect(confirm).toHaveAttribute('aria-disabled', 'false'));
  expect(confirm).toHaveFocus();
});

it('keeps focus on Test the new key while the new key is tried', async () => {
  const verifying = held();
  vi.mocked(verifySshServer).mockReturnValueOnce(verifying.promise);
  open(
    server({
      status: 'ready',
      pinned_address: SCAN.address,
      host_key: SCAN.host_keys[0],
      pending_public_key: 'ssh-ed25519 BBBBnew',
      pending_install_command: "printf '%s\\n' 'ssh-ed25519 BBBBnew' >> ~/.ssh/authorized_keys",
    }),
  );
  const test = screen.getByRole('button', { name: 'Test the new key' });
  press(test);
  waits(test, verifySshServer);

  await verifying.refuse(new Error('The new key was refused.'));
  await waitFor(() => expect(test).toHaveAttribute('aria-disabled', 'false'));
  expect(test).toHaveFocus();
});

it('gives focus to Close once the check passes, not to the x in the corner', async () => {
  const verifying = held();
  vi.mocked(verifySshServer).mockReturnValueOnce(verifying.promise);
  open(server({ revision: 2, scan: SCAN }));
  press(screen.getByRole('button', { name: 'Confirm and test login' }));
  await verifying.answer(
    server({
      revision: 3,
      status: 'ready',
      pinned_address: SCAN.address,
      host_key: SCAN.host_keys[0],
    }),
  );
  expect(await screen.findByRole('status')).toHaveTextContent('gpu is ready');
  // The corner's x is named Close too; this is the one that says it.
  const close = screen
    .getAllByRole('button', { name: 'Close' })
    .find((button) => button.textContent === 'Close');
  expect(close).toHaveFocus();
});
