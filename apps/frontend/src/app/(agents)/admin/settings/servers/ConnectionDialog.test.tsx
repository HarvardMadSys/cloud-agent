// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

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
