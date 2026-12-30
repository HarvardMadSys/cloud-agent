// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeConnection, ComputeProvider } from '@/lib/api/compute';
import { connectionFields, providerFields } from '@/test/compute';

import { ConnectionDialog } from './ConnectionDialog';

vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  saveComputeConnection: vi.fn(),
}));

const cloud = (id: string, label: string): ComputeProvider => ({
  ...providerFields,
  id,
  label,
  modes: ['provision'],
  capabilities: {},
  fields: [],
  connection_fields: [],
  secret_label: `${label} secret`,
});
const account = (revision: number): ComputeConnection => ({
  ...connectionFields,
  id: 'lab',
  name: 'lab account',
  provider_id: 'cloudlab',
  configuration: {},
  status: 'verified',
  masked_summary: '',
  revision,
  blocked_reasons: [],
});
const saved = () => vi.mocked(api.saveComputeConnection).mock.calls[0];

beforeEach(() => {
  vi.mocked(api.saveComputeConnection).mockResolvedValue({ connection: account(5) });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('sends nothing that was typed for one provider to another', async () => {
  const providers = [cloud('cloudlab', 'CloudLab'), cloud('chameleon', 'Chameleon')];
  render(<ConnectionDialog providers={providers} onSaved={vi.fn()} onClose={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('Account name'), { target: { value: 'lab account' } });
  fireEvent.change(screen.getByLabelText('CloudLab secret'), { target: { value: 'lab-token' } });
  fireEvent.click(screen.getByRole('radio', { name: 'Chameleon' }));
  const secret = screen.getByLabelText('Chameleon secret');
  expect(secret).toHaveValue('');
  expect(screen.getByLabelText('Account name')).toHaveValue('');
  fireEvent.change(secret, { target: { value: 'chameleon-secret' } });
  fireEvent.click(screen.getByRole('button', { name: 'Add and check' }));
  await waitFor(() => expect(api.saveComputeConnection).toHaveBeenCalledOnce());
  expect(saved()[0]).toEqual({
    name: 'Chameleon account',
    provider_id: 'chameleon',
    configuration: {},
    secret: 'chameleon-secret',
  });
});

it('saves an edit over the revision that the form was opened with', async () => {
  const form = (revision: number) => (
    <ConnectionDialog
      providers={[cloud('cloudlab', 'CloudLab')]}
      connection={account(revision)}
      onSaved={vi.fn()}
      onClose={vi.fn()}
    />
  );
  const { rerender } = render(form(4));
  fireEvent.change(screen.getByLabelText('Account name'), { target: { value: 'mine' } });
  // Another administrator saved it meanwhile. The control plane has to refuse this one.
  rerender(form(9));
  fireEvent.click(screen.getByRole('button', { name: 'Save and check' }));
  await waitFor(() => expect(api.saveComputeConnection).toHaveBeenCalledOnce());
  expect(saved()[0]).toMatchObject({ name: 'mine', expected_revision: 4 });
});

describe('an SSH key', () => {
  const ssh: ComputeProvider = {
    ...cloud('existing_ssh', 'Existing SSH server'),
    connection_fields: [{ key: 'known_hosts', label: 'Verified host keys', type: 'textarea' }],
    secret_label: 'SSH private key',
  };
  const key: ComputeConnection = {
    ...account(1),
    id: 'lab-key',
    name: 'Lab key',
    provider_id: 'existing_ssh',
    configuration: { known_hosts: 'verified-public-key' },
  };
  const edit = (keepsConfiguration = false) =>
    render(
      <ConnectionDialog
        providers={[ssh]}
        connection={key}
        keepsConfiguration={keepsConfiguration}
        onSaved={vi.fn()}
        onClose={vi.fn()}
      />,
    );

  it('is sent in the request alone, and never filled in from what is saved', async () => {
    const local = vi.spyOn(Storage.prototype, 'setItem');
    edit();
    expect(screen.getByLabelText('SSH private key')).toHaveValue('');
    expect(screen.getByLabelText('Verified host keys')).toHaveValue('verified-public-key');
    fireEvent.change(screen.getByLabelText('SSH private key'), {
      target: { value: 'sensitive-private-key' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save and check' }));
    await waitFor(() => expect(api.saveComputeConnection).toHaveBeenCalledOnce());
    expect(saved()).toEqual([
      expect.objectContaining({ secret: 'sensitive-private-key' }),
      'lab-key',
    ]);
    expect(local).not.toHaveBeenCalled();
    local.mockRestore();
  });

  it('keeps the secret it has when none is typed', async () => {
    edit();
    fireEvent.click(screen.getByRole('button', { name: 'Save and check' }));
    await waitFor(() => expect(api.saveComputeConnection).toHaveBeenCalledOnce());
    expect(saved()[0]).not.toHaveProperty('secret');
  });

  it('asks for no host keys where the servers register their own', async () => {
    edit(true);
    expect(screen.queryByLabelText('Verified host keys')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.saveComputeConnection).toHaveBeenCalledOnce());
    expect(saved()[0]).not.toHaveProperty('configuration');
  });
});
