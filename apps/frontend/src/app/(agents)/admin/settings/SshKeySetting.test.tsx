// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api/compute', () => ({ setComputeSshKey: vi.fn() }));

import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { setComputeSshKey, type ComputeConnection } from '@/lib/api/compute';

import SshKeySetting from './SshKeySetting';

const key = (id: string, name: string, publicKey?: string): ComputeConnection => ({
  id,
  name,
  provider_id: 'existing_ssh',
  configuration: publicKey ? { public_key: publicKey } : {},
  status: 'verified',
  masked_summary: 'SSH credential configured',
  revision: 1,
  blocked_reasons: [],
});
const keys = [
  { ...key('key-a', 'Lab key', 'ssh-ed25519 AAAAlab'), public_key_fingerprint: 'SHA256:labKey' },
  key('key-b', 'Spare key'),
];

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(setComputeSshKey).mockResolvedValue({ ssh_connection_id: 'key-b' });
});
afterEach(cleanup);

describe('the SSH key every server signs in with', () => {
  it('shows the key named now with the public half to install, and saves another', async () => {
    const saved = vi.fn();
    render(<SshKeySetting current="key-a" keys={keys} onSaved={saved} />);
    const picker = screen.getByLabelText('SSH key every server signs in with');
    expect(optionNames(picker)).toEqual(['Select a saved SSH key', 'Lab key', 'Spare key']);
    expect(picker).toHaveTextContent('Lab key');
    // Named below the picker as everywhere else, with its fingerprint.
    expect(screen.getByText('SHA256:labKey').parentElement).toHaveTextContent(
      /^Lab keySHA256:labKey$/,
    );
    expect(screen.getByText('ssh-ed25519 AAAAlab')).toBeInTheDocument();
    const save = screen.getByRole('button', { name: 'Save SSH key' });
    expect(save).toBeDisabled();

    chooseOption(picker, 'Spare key');
    fireEvent.click(save);
    await waitFor(() => expect(setComputeSshKey).toHaveBeenCalledWith('key-b'));
    expect(saved).toHaveBeenCalledOnce();
    expect(await screen.findByRole('status')).toHaveTextContent(
      'Every server now signs in with Spare key.',
    );
  });

  it('says where to add one when none is saved, and keeps a refused choice to retry', async () => {
    const { rerender } = render(<SshKeySetting current={null} keys={[]} onSaved={vi.fn()} />);
    expect(screen.getByLabelText('SSH key every server signs in with')).toHaveTextContent(
      'No SSH key is saved yet',
    );
    expect(
      screen.getByText(
        'Add or generate one under Accounts & SSH keys below, or let Server setup add one.',
      ),
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'Save SSH key' })).toBeDisabled();

    vi.mocked(setComputeSshKey).mockRejectedValueOnce(new Error('Choose a saved SSH key.'));
    rerender(<SshKeySetting current={null} keys={keys} onSaved={vi.fn()} />);
    chooseOption(screen.getByLabelText('SSH key every server signs in with'), 'Lab key');
    fireEvent.click(screen.getByRole('button', { name: 'Save SSH key' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Choose a saved SSH key.');
    expect(screen.getByLabelText('SSH key every server signs in with')).toHaveTextContent(
      'Lab key',
    );
  });

  it('follows a key named elsewhere, as Server setup names the key it adds', () => {
    const { rerender } = render(<SshKeySetting current={null} keys={keys} onSaved={vi.fn()} />);
    rerender(<SshKeySetting current="key-b" keys={keys} onSaved={vi.fn()} />);
    expect(screen.getByLabelText('SSH key every server signs in with')).toHaveTextContent(
      'Spare key',
    );
  });
});
