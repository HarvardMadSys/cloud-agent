// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeAllocation, ComputeCatalog, ComputeConnection } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { allocationFields, connectionFields, providerFields, renewalPolicy } from '@/test/compute';
import { expectReady } from '@/test/heldRequest';

import { CredentialNotes } from './ComputeCredentials';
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
  revision: 0,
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

    fireEvent.click(screen.getByRole('button', { name: 'Check account' }));

    expect(await screen.findByText(userGone)).toBeInTheDocument();
    // Why this check failed says more than what it left on the account.
    expect(screen.queryByText(/The provider rejected this credential/)).not.toBeInTheDocument();
    expect(screen.getByText(/^Refused/)).toBeInTheDocument();
    expect(api.getComputeConnections).toHaveBeenCalledTimes(1);
  });

  it('keeps the error when the account cannot be reloaded', async () => {
    vi.mocked(api.validateComputeConnection).mockRejectedValue(
      new APIError('credential_invalid', 'CloudLab rejected this API token.', 422),
    );
    vi.mocked(api.getComputeConnections).mockRejectedValue(new Error('offline'));
    render(<Access />);

    fireEvent.click(screen.getByRole('button', { name: 'Check account' }));

    expect(await screen.findByText('CloudLab rejected this API token.')).toBeInTheDocument();
    expectReady(screen.getByRole('button', { name: 'Check account' }));
  });

  it('says so without a check, from what is recorded on it', () => {
    render(
      <ServerAccess
        allocation={server}
        allocations={[server]}
        catalog={catalog}
        connections={[rejected]}
        onSaved={() => undefined}
      />,
    );
    expect(screen.getByText(/The provider rejected this credential/)).toBeVisible();
  });

  it('explains itself once chosen', () => {
    render(<CredentialNotes selected={rejected} />);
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

    const access = screen.getByRole('region', { name: 'Sign-in to this server' });
    expect(access).toHaveTextContent(
      'SSH keyagent26SHA256:nodeKeyPublicHalfAdded 3d ago by ada …00000A',
    );
    expect(within(access).getByText('3d ago')).toHaveAttribute('dateTime', added);
    // The account keeps its name alone: it has no fingerprint.
    expect(access).toHaveTextContent('CloudLab accountcloudlab agentfiChecked');
  });
});

describe('what a server is signed in to with', () => {
  const show = (over: Partial<ComputeAllocation>, saved = [account], usable = true) =>
    render(
      <ServerAccess
        allocation={{ ...server, ...over }}
        allocations={[server]}
        catalog={{ ...catalog, secret_store_configured: usable }}
        connections={saved}
        onSaved={() => undefined}
      />,
    );
  const node = (id: string, port: number | null = 22) => ({
    id,
    name: id,
    hosts: [],
    username: 'operator',
    address: `${id}.example.org`,
    port,
  });

  it('has the address of each machine, with a port that is not the usual one', () => {
    show({ nodes: [node('one')] });
    expect(screen.getByText('Address').nextSibling).toHaveTextContent(/^operator@one.example.org$/);
    cleanup();
    show({ nodes: [node('one'), node('two', 2222)] });
    expect(screen.getByText('Address of two').nextSibling).toHaveTextContent(
      'operator@two.example.org:2222',
    );
    cleanup();
    // The provider has not said the address of the other one yet.
    show({ nodes: [{ ...node('one'), address: null }, node('two')] });
    expect(screen.getByText('Address of two')).toBeVisible();
    expect(screen.queryByText('Address of one')).not.toBeInTheDocument();
  });

  it('says what could not be loaded, and that nothing is saved', () => {
    show({ ssh_connection_id: 'gone' });
    expect(screen.getByText('Some access settings could not be loaded.')).toBeVisible();
    cleanup();
    show({ connection_id: null });
    expect(screen.getByText('No saved access settings for this server.')).toBeVisible();
  });

  it.each([
    ['counts the servers that use the account too', 'ready', 1],
    ['leaves out one that has ended, and says nothing of a single one', 'terminated', 0],
  ])('%s, where it is edited', async (_what, state, said) => {
    render(
      <ServerAccess
        allocation={server}
        allocations={[server, { ...server, id: 'resource-b', state } as ComputeAllocation]}
        catalog={catalog}
        connections={[account]}
        onSaved={vi.fn()}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /^Edit/ }));
    await screen.findByRole('dialog');
    expect(screen.queryAllByText('Used by 2 servers. Changes apply to all of them.')).toHaveLength(
      said,
    );
    expect(screen.queryAllByText(/^Used by/)).toHaveLength(said);
  });

  it('cannot be checked or edited where no secret can be kept', () => {
    show({}, [account], false);
    expect(screen.getByRole('button', { name: 'Check account' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Edit account' })).toBeDisabled();
  });
});
