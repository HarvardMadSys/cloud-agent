// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { optionNames } from '@/components/ui/__tests__/select';
import * as api from '@/lib/api/compute';
import type { ComputeAllocation, ComputeCatalog, ComputeConnection } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { allocationFields, connectionFields, providerFields, renewalPolicy } from '@/test/compute';
import { expectReady } from '@/test/heldRequest';

import { CredentialPicker, type CredentialDraft } from './ComputeCredentials';
import ServerAccess from './ServerAccess';

vi.mock('@/lib/api/compute', () => ({
  getComputeConnections: vi.fn(),
  validateComputeConnection: vi.fn(),
  saveComputeConnection: vi.fn(),
}));

const provider: ComputeCatalog['providers'][number] = {
  ...providerFields,
  id: 'cloudlab',
  label: 'CloudLab',
  modes: ['provision', 'attach'],
  capabilities: { extend: true, import: true },
  requires_ssh_connection: true,
  fields: [],
  connection_fields: [],
  secret_label: 'Portal API token',
};
const catalog: ComputeCatalog = {
  ssh_connection_id: null,
  secret_store_configured: true,
  deployment_profiles: [],
  providers: [provider],
};
const account: ComputeConnection = {
  ...connectionFields,
  id: 'cloudlab-account',
  name: 'cloudlab agentfi',
  provider_id: 'cloudlab',
  configuration: {},
  status: 'verified',
  masked_summary: 'API token configured',
  revision: 3,
  blocked_reasons: [],
};
const rejected: ComputeConnection = {
  ...account,
  status: 'rejected',
  blocked_reasons: [
    {
      code: 'credential_rejected',
      message:
        'The provider rejected this credential. Save a working one with Edit account, then press Check.',
    },
  ],
};
const server: ComputeAllocation = {
  ...allocationFields,
  id: 'resource-a',
  name: 'test',
  provider_id: 'cloudlab',
  connection_id: 'cloudlab-account',
  ssh_connection_id: null,
  state: 'unknown',
  external_id: 'experiment-a',
  expires_at: null,
  observed_at: null,
  revision: 1,
  allowed_actions: ['remove'],
  blocked_reasons: [],
  nodes: [],
  policy: renewalPolicy(),
};

function Access() {
  const [connections, setConnections] = useState([account]);
  return (
    <ServerAccess
      allocation={server}
      allocations={[server]}
      catalog={catalog}
      connections={connections}
      onSaved={(saved) =>
        setConnections((all) => all.map((item) => (item.id === saved.id ? saved : item)))
      }
    />
  );
}

beforeEach(() => {
  vi.resetAllMocks();
});

afterEach(cleanup);

describe('an account the provider rejects', () => {
  it('shows why Check failed and the account state it left behind', async () => {
    const userGone =
      'CloudLab no longer has the user this API token belongs to. Sign in to CloudLab as an active user, create a Portal API token, and save it on this CloudLab account.';
    vi.mocked(api.validateComputeConnection).mockRejectedValue(
      new APIError('credential_invalid', userGone, 422),
    );
    vi.mocked(api.getComputeConnections).mockResolvedValue({ connections: [rejected] });
    render(<Access />);
    expect(screen.queryByText(/rejected this credential/)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Check' }));

    expect(await screen.findByText(userGone)).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByText(/The provider rejected this credential/)).toBeInTheDocument(),
    );
    expect(api.getComputeConnections).toHaveBeenCalledTimes(1);
  });

  it('keeps the error when the account cannot be reloaded', async () => {
    vi.mocked(api.validateComputeConnection).mockRejectedValue(
      new APIError('credential_invalid', 'CloudLab rejected this API token.', 422),
    );
    vi.mocked(api.getComputeConnections).mockRejectedValue(new Error('offline'));
    render(<Access />);

    fireEvent.click(screen.getByRole('button', { name: 'Check' }));

    expect(await screen.findByText('CloudLab rejected this API token.')).toBeInTheDocument();
    expectReady(screen.getByRole('button', { name: 'Check' }));
  });

  it('is marked in the account picker and explains itself once chosen', () => {
    const draft: CredentialDraft = { selection: '', name: '', values: {}, secret: '' };
    const { rerender } = render(
      <CredentialPicker
        provider={provider}
        connections={[rejected, { ...account, id: 'other', name: 'agent26' }]}
        value={draft}
        onChange={() => undefined}
      />,
    );

    expect(optionNames(screen.getByRole('combobox', { name: 'Use CloudLab account' }))).toEqual(
      expect.arrayContaining(['cloudlab agentfi (rejected)', 'agent26']),
    );

    rerender(
      <CredentialPicker
        provider={provider}
        connections={[rejected]}
        value={{ ...draft, selection: rejected.id }}
        onChange={() => undefined}
      />,
    );
    expect(screen.getByText(/The provider rejected this credential/)).toBeInTheDocument();
  });
});

describe("a server's SSH key", () => {
  it('is named with its fingerprint, when it was added and who added it', () => {
    const added = new Date(Date.now() - 3 * 86_400_000).toISOString();
    const key: ComputeConnection = {
      ...account,
      id: 'node-key',
      name: 'agent26',
      provider_id: 'existing_ssh',
      masked_summary: 'SSH private key configured',
      public_key_fingerprint: 'SHA256:nodeKeyPublicHalf',
      created_at: added,
      added_by: {
        actor_id: 'admin:01KQ7ADA00000000000000000A',
        actor_type: 'admin',
        actor_account_id: '01KQ7ADA00000000000000000A',
        actor_label: 'ada',
        actor_deleted: false,
        actor_erased: false,
      },
    };
    render(
      <ServerAccess
        allocation={{ ...server, ssh_connection_id: 'node-key' }}
        allocations={[server]}
        catalog={catalog}
        connections={[account, key]}
        onSaved={() => undefined}
      />,
    );

    const access = screen.getByRole('region', { name: 'Server access' });
    expect(access).toHaveTextContent(
      'SSH keyagent26SHA256:nodeKeyPublicHalfAdded 3d ago by ada …00000A',
    );
    expect(within(access).getByText('3d ago')).toHaveAttribute('dateTime', added);
    // The account keeps its name alone: it has no fingerprint.
    expect(access).toHaveTextContent('CloudLab accountcloudlab agentfiEdit account');
  });
});
