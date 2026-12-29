// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { scanSshServer, verifySshServer, type SshServerApi } from '@/lib/api/sshServers';
import { SshCheckDialog } from './SshCheckDialog';
import { expectWaiting, held, press } from '@/test/heldRequest';
import { sshServer } from '@/test/sshServers';

// A browser takes focus from a disabled button.

vi.mock('@/lib/api/sshServers', () => ({
  scanSshServer: vi.fn(),
  verifySshServer: vi.fn(),
}));

const FINGERPRINT = 'SHA256:abcdefghijklmnop';
const SCAN = {
  address: '93.184.216.34',
  host_keys: [{ type: 'ssh-ed25519', fingerprint: FINGERPRINT }],
};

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

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

it('keeps focus on Read host key while the host key is read, and after', async () => {
  const scanning = held<SshServerApi>();
  vi.mocked(scanSshServer).mockReturnValueOnce(scanning.promise);
  open(sshServer());
  const read = screen.getByRole('button', { name: 'Read host key' });
  press(read);
  expect(read).toHaveTextContent('Reading…');
  expectWaiting(read, scanSshServer);

  await scanning.answer(sshServer({ revision: 2, scan: SCAN }));
  expect(screen.getByText(FINGERPRINT)).toBeInTheDocument();
  expect(read).toHaveTextContent('Read host key');
  expect(read).toHaveAttribute('aria-disabled', 'false');
  expect(read).toHaveFocus();
});

it('keeps focus on Confirm and test login while the login is tried, and once it is refused', async () => {
  const verifying = held<SshServerApi>();
  vi.mocked(verifySshServer).mockReturnValueOnce(verifying.promise);
  open(sshServer({ revision: 2, scan: SCAN }));
  const confirm = screen.getByRole('button', { name: 'Confirm and test login' });
  press(confirm);
  expect(confirm).toHaveTextContent('Logging in…');
  expectWaiting(confirm, verifySshServer);
  expect(confirm).toHaveAttribute('aria-busy', 'true');

  await verifying.refuse(new Error('The login was refused.'));
  expect(await screen.findByRole('alert')).toHaveTextContent('The login was refused.');
  await waitFor(() => expect(confirm).toHaveAttribute('aria-disabled', 'false'));
  expect(confirm).toHaveFocus();
});

it('keeps focus on Test the new key while the new key is tried', async () => {
  const verifying = held<SshServerApi>();
  vi.mocked(verifySshServer).mockReturnValueOnce(verifying.promise);
  open(
    sshServer({
      status: 'ready',
      pinned_address: SCAN.address,
      host_key: SCAN.host_keys[0],
      pending_public_key: 'ssh-ed25519 BBBBnew',
      pending_install_command: "printf '%s\\n' 'ssh-ed25519 BBBBnew' >> ~/.ssh/authorized_keys",
    }),
  );
  const test = screen.getByRole('button', { name: 'Test the new key' });
  press(test);
  expectWaiting(test, verifySshServer);
  expect(test).toHaveAttribute('aria-busy', 'true');

  await verifying.refuse(new Error('The new key was refused.'));
  await waitFor(() => expect(test).toHaveAttribute('aria-disabled', 'false'));
  expect(test).toHaveFocus();
});

it('gives focus to Close once the check passes, not to the x in the corner', async () => {
  const verifying = held<SshServerApi>();
  vi.mocked(verifySshServer).mockReturnValueOnce(verifying.promise);
  open(sshServer({ revision: 2, scan: SCAN }));
  press(screen.getByRole('button', { name: 'Confirm and test login' }));
  await verifying.answer(
    sshServer({
      revision: 3,
      status: 'ready',
      pinned_address: SCAN.address,
      host_key: SCAN.host_keys[0],
    }),
  );
  expect(await screen.findByRole('status')).toHaveTextContent('gpu is ready');
  const close = screen
    .getAllByRole('button', { name: 'Close' })
    .find((button) => button.textContent === 'Close');
  expect(close).toHaveFocus();
});

it('says what to do when the browser refuses to copy the command', async () => {
  const writeText = vi.fn().mockRejectedValueOnce(new Error('refused'));
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  open(sshServer());
  fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Could not copy. Select the command and copy it.',
  );

  writeText.mockResolvedValueOnce(undefined);
  fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
  expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('takes the failed copy away with the command it is about', async () => {
  const writeText = vi.fn().mockRejectedValue(new Error('refused'));
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  const scanning = held<SshServerApi>();
  vi.mocked(scanSshServer).mockReturnValueOnce(scanning.promise);
  open(sshServer());
  fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
  expect(await screen.findByRole('alert')).toBeInTheDocument();

  press(screen.getByRole('button', { name: 'Read host key' }));
  await scanning.answer(sshServer({ revision: 2, scan: SCAN, install_command: 'echo another' }));
  expect(screen.getByText('echo another')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
