// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';
import {
  allocationFields,
  hostFields,
  nodeAddress,
  renewalPolicy,
  serverHost,
} from '@/test/compute';

import ComputeServerList from './ComputeServerList';
import { State } from './serverCells';

// These read the table unless one asks for the dials, which ServerDials.test.tsx reads too.
const view = vi.hoisted(() => ({ asTable: true }));
vi.mock('./serversView', () => ({ useServersAsTable: () => [view.asTable, () => undefined] }));

afterEach(() => {
  cleanup();
  view.asTable = true;
  vi.restoreAllMocks();
});

function creating(over: Partial<ComputeAllocation> = {}): ComputeAllocation {
  return {
    ...allocationFields,
    id: 'resource-a',
    name: 'new-server',
    provider_id: 'cloudlab',
    state: 'pending',
    external_id: null,
    expires_at: null,
    observed_at: null,
    created_at: new Date(Date.now() - 6 * 60_000).toISOString(),
    revision: 1,
    allowed_actions: ['remove'],
    blocked_reasons: [],
    nodes: [],
    policy: {
      enabled: false,
      renew_before_seconds: 3600,
      extend_to_horizon_seconds: 14400,
      stop_new_groups_before_seconds: 1800,
      stop_claims_before_seconds: 300,
      move_out_before_seconds: 7200,
      reason: '',
      rotation_enabled: false,
      max_node_age_seconds: 604800,
      node_types: [],
      node_type_binding: 'phystype',
    },
    ...over,
  };
}

function status(allocation: ComputeAllocation, hosts: ComputeServerSnapshot['hosts'] = []) {
  render(
    <ComputeServerList
      allocations={[allocation]}
      inventory={{
        allocations: [allocation],
        hosts,
        active_host: null,
        observed_at: '2026-12-20T05:10:00Z',
      }}
      catalog={null}
      activeHost={null}
    />,
  );
  return within(screen.getByRole('table', { name: 'Server inventory' }));
}

describe('a server being created', () => {
  it('says it is creating, and since when', () => {
    expect(status(creating()).getByText('Creating · started 6 min ago')).toBeInTheDocument();
  });

  it('counts a server the provider never answered for as creating too', () => {
    expect(
      status(creating({ state: 'unknown' })).getByText('Creating · started 6 min ago'),
    ).toBeInTheDocument();
  });

  it('keeps the state of a server that was read once', () => {
    const lost = creating({ state: 'unknown', observed_at: '2026-12-20T05:00:00Z' });
    expect(status(lost).getByText('Unknown')).toBeInTheDocument();
  });

  it('says why its setup stopped while its host, written down before the install, is silent', () => {
    const stopped = creating({
      state: 'ready',
      external_id: 'experiment-a',
      observed_at: '2026-12-20T05:00:00Z',
      nodes: [{ ...nodeAddress, id: 'node-1', name: 'node 1', hosts: ['host-a'] }],
      creation: {
        id: 'op-1',
        kind: 'acquire',
        state: 'blocked',
        message: 'Host deployment needs attention.',
        blocked_reasons: [{ code: 'kvm', message: 'KVM is required for sandbox isolation.' }],
        can_retry: true,
      },
    });
    const silent = serverHost('host-a', 'enrolling', {
      allocation_id: 'resource-a',
      compute_node_id: 'node-1',
      last_heartbeat_at: null,
    });
    const table = status(stopped, [silent]);
    expect(table.getByText('Setup stopped')).toBeInTheDocument();
    expect(
      table.getByText(
        'KVM is required for sandbox isolation. Fix the server, then retry the setup.',
      ),
    ).toBeInTheDocument();
    expect(table.queryByText(/enrolling/i)).toBeNull();
  });

  const token = { code: 'credential_address_changed', message: 'Enter the token again.' };
  const kvm = { code: 'kvm', message: 'KVM is missing.' };
  it.each([
    [
      'its account needs the token',
      token,
      [token],
      /^Enter the token again\. Retry the setup once/,
    ],
    ['of the node, and the account needs its token', kvm, [token], /^Enter the token again\.$/],
    ['of the node alone', kvm, [], /^KVM is missing\. Retry the setup once/],
  ])('leads to the account only beside its reason: %s', (_, stoppedBy, now, text) => {
    const table = status(
      creating({
        management_mode: 'manage',
        policy: renewalPolicy({ enabled: true }),
        connection_id: 'main',
        blocked_reasons: now,
        creation: {
          id: 'op-1',
          kind: 'acquire',
          state: 'blocked',
          message: '',
          blocked_reasons: [stoppedBy],
          can_retry: true,
        },
      }),
    );
    expect(table.getByText('Setup stopped')).toBeInTheDocument();
    const link = table.getByRole('link', { name: now.length ? 'Open the account' : 'Review' });
    const account = '/admin/settings/servers/cloud-accounts?edit=main';
    if (now.length) expect(link).toHaveAttribute('href', account);
    else expect(link).not.toHaveAttribute('href', account);
    expect(table.getByText(text, { ignore: 'a' })).toBeInTheDocument();
  });
});

describe('the dot beside a status', () => {
  it.each([
    ['Online', 'bg-status-success-mark'],
    ['offline', 'bg-status-error-mark'],
    ['failed', 'bg-status-error-mark'],
    ['paused', 'bg-status-warning-mark'],
    ['Released', 'bg-border-strong'],
  ])('of "%s" is %s', (label, colour) => {
    const { container } = render(<State label={label} />);
    expect(container.querySelector('[aria-hidden]')).toHaveClass(colour);
  });
});

describe("a server's row", () => {
  const ready = creating({
    state: 'ready',
    name: 'node-b',
    observed_at: '2026-12-20T05:00:00Z',
    expires_at: new Date(Date.now() + 40.5 * 60_000).toISOString(),
    nodes: [{ ...nodeAddress, id: 'node-1', name: 'node 1', hosts: ['host-b'] }],
  });

  function row(
    loadOf?: Parameters<typeof ComputeServerList>[0]['loadOf'],
    expiresAt = ready.expires_at,
    over: Partial<ComputeAllocation> = {},
  ) {
    const server = { ...ready, expires_at: expiresAt, ...over };
    render(
      <ComputeServerList
        allocations={[server]}
        inventory={{
          allocations: [server],
          hosts: [
            {
              ...hostFields,
              host: 'host-b',
              status: 'online',
              // One of them never started, which no page lists.
              retained_groups: 4,
              running_sandboxes: 1,
              stopped_sandboxes: 2,
              allocation_id: ready.id,
              compute_node_id: 'node-1',
            },
          ],
          active_host: 'host-b',
          observed_at: '2026-12-20T05:10:00Z',
        }}
        catalog={null}
        activeHost="host-b"
        loadOf={loadOf}
      />,
    );
    const table = screen.getByRole('table', { name: 'Server inventory' });
    const columns = within(table)
      .getAllByRole('columnheader')
      .map((column) => column.textContent);
    return { columns, cells: within(within(table).getByRole('row', { name: 'node-b' })) };
  }

  it.each([
    [16.5, '16 days left', false],
    [2.5, '2 days left', true],
    [-1, 'Ended', true],
  ])('says of a lease with %s days to go: %s', (days, text, soon) => {
    const { cells } = row(undefined, new Date(Date.now() + days * 86_400_000).toISOString());
    const lease = cells.getByText(text);
    if (soon) expect(lease).toHaveClass('text-status-warning');
    else expect(lease).not.toHaveClass('text-status-warning');
  });

  it('says of a lease that waits for its account at any time before its end', () => {
    const far = new Date(Date.now() + 30.5 * 86_400_000).toISOString();
    const reason = { code: 'credential_address_changed', message: 'Enter it again.' };
    const waiting = {
      management_mode: 'manage',
      policy: renewalPolicy({ enabled: true }),
      connection_id: 'main',
      blocked_reasons: [reason],
    } satisfies Partial<ComputeAllocation>;
    const { cells } = row(undefined, far, waiting);
    expect(cells.getByText('30 days left')).toHaveClass('text-status-warning');
    expect(cells.getByText(/Its lease is not renewed: its CloudLab account/)).toBeInTheDocument();
    const account = '/admin/settings/servers/cloud-accounts?edit=main';
    expect(cells.getByRole('link', { name: 'Open the account' })).toHaveAttribute('href', account);
    cleanup();
    // One that is not to be renewed says why nothing is asked of its provider.
    const other = row(undefined, far, { ...waiting, policy: renewalPolicy() }).cells;
    expect(other.getByText('30 days left')).not.toHaveClass('text-status-warning');
    expect(other.getByText(/Enter it again\./)).toBeInTheDocument();
    expect(other.getByRole('link', { name: 'Open the account' })).toHaveAttribute('href', account);
  });

  it('reads across the columns the table names', () => {
    const asked: string[][] = [];
    const { columns, cells } = row((hosts) => {
      asked.push(hosts);
      return {
        slots: { text: '1 / 8', title: null, running: 1, limit: 8 },
        cpu: { text: '12%', share: 0.12, title: null },
        memory: { text: '18%', share: 0.18, title: null },
        stale: false,
      };
    });
    expect(columns).toEqual(['Server', 'Status', 'Turns', 'CPU', 'Memory', 'Sandboxes', 'Lease']);
    expect(cells.getByRole('rowheader')).toHaveTextContent('node-b');
    expect(cells.getByRole('rowheader')).toHaveTextContent('cloudlab');
    expect(cells.getByRole('rowheader')).toHaveTextContent('New sandboxes start here');
    expect(cells.getByText('Online')).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '1 / 8' })).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '12%' })).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '18%' })).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '1 running · 2 stopped' })).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '40 minutes left' })).toBeInTheDocument();
    expect(cells.getByRole('link', { name: 'node-b' })).toHaveAttribute(
      'href',
      `/admin/servers/${ready.id}`,
    );
    expect(asked[0]).toContain('host-b');
  });

  const renderGroup = (loadOf?: Parameters<typeof ComputeServerList>[0]['loadOf']) => {
    const group = {
      ...ready,
      nodes: ['host-b', 'host-c'].map((host) => ({
        ...nodeAddress,
        id: `node-${host}`,
        name: `node ${host}`,
        hosts: [host],
      })),
    };
    render(
      <ComputeServerList
        allocations={[group]}
        inventory={{
          allocations: [group],
          hosts: ['host-b', 'host-c', 'host-d'].map((host, index) => ({
            ...hostFields,
            host,
            status: index === 0 ? 'online' : 'offline',
            retained_groups: 9,
            running_sandboxes: index,
            stopped_sandboxes: 1,
            allocation_id: ready.id,
            compute_node_id: index < 2 ? `node-${host}` : null,
          })),
          active_host: null,
          observed_at: '2026-12-20T05:10:00Z',
        }}
        catalog={null}
        activeHost={null}
        loadOf={loadOf}
      />,
    );
  };

  it('lists the machines of a group under it, each with its own sandboxes', () => {
    renderGroup();
    const cells = (name: string) => within(screen.getByRole('row', { name }));
    const sandboxes = (name: string, count: string) =>
      expect(cells(name).getByRole('cell', { name: count })).toBeInTheDocument();
    sandboxes('node-b', '3 running · 3 stopped');
    sandboxes('node host-b, node-b', '0 running · 1 stopped');
    const offline = cells('node host-c, node-b');
    expect(offline.getByText('Offline')).toBeInTheDocument();
    sandboxes('node host-c, node-b', '1 running · 1 stopped');
    expect(offline.getByRole('link')).toHaveAttribute('href', '/admin/servers/host-c');
    // On none of the machines, and in the group's total.
    sandboxes('host-d, node-b', '2 running · 1 stopped');
  });

  it('draws the group as a card that counts its machines alone', () => {
    view.asTable = false;
    renderGroup(() => ({
      slots: { text: '1 / 4', title: null, running: 1, limit: 4 },
      cpu: { text: '12%', share: 0.12, title: null },
      memory: { text: '18%', share: 0.18, title: null },
      stale: false,
    }));
    const card = screen.getByRole('listitem', { name: 'node-b' });
    expect(card).toHaveTextContent('2 nodes');
    expect(card).not.toHaveTextContent('New sandboxes start here');
    const line = (name: string) => within(card).getByRole('listitem', { name });
    expect(line('host-d')).toHaveTextContent('2 sandboxes running · 1 stopped');
    // The free places of a machine that is offline are not on offer.
    expect(line('node host-b').querySelector('[data-closed="true"]')).toBeNull();
    expect(line('node host-c').querySelector('[data-closed="true"]')).not.toBeNull();
  });

  it('says so when nothing reports a load, and never a zero', () => {
    const { cells } = row();
    expect(cells.getByRole('cell', { name: 'None' })).toBeInTheDocument();
    expect(cells.getAllByRole('cell', { name: 'Not measured' })).toHaveLength(2);
  });

  it('has a button to the columns past its edge when the table is wider than its box', () => {
    vi.spyOn(Element.prototype, 'scrollWidth', 'get').mockReturnValue(880);
    vi.spyOn(Element.prototype, 'clientWidth', 'get').mockReturnValue(707);
    row();
    expect(screen.getByRole('button', { name: 'Show the remaining columns' })).toBeInTheDocument();
  });
});
