// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ComputeAllocation } from '@/lib/api/compute';
import { allocationFields, hostFields, nodeAddress } from '@/test/compute';

import ComputeServerList from './ComputeServerList';

afterEach(() => {
  cleanup();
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

function status(allocation: ComputeAllocation) {
  render(
    <ComputeServerList
      allocations={[allocation]}
      inventory={{
        allocations: [allocation],
        hosts: [],
        active_host: null,
        observed_at: '2026-12-20T05:10:00Z',
      }}
      catalog={null}
      activeHost={null}
      onManage={vi.fn()}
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
});

describe("a server's row", () => {
  const ready = creating({
    state: 'ready',
    name: 'node-b',
    observed_at: '2026-12-20T05:00:00Z',
    expires_at: new Date(Date.now() + 40 * 60_000).toISOString(),
    nodes: [{ ...nodeAddress, id: 'node-1', name: 'node 1', hosts: ['host-b'] }],
  });

  function row(loadOf?: Parameters<typeof ComputeServerList>[0]['loadOf']) {
    render(
      <ComputeServerList
        allocations={[ready]}
        inventory={{
          allocations: [ready],
          hosts: [
            {
              ...hostFields,
              host: 'host-b',
              status: 'online',
              retained_groups: 2,
              allocation_id: ready.id,
              compute_node_id: 'node-1',
            },
          ],
          active_host: 'host-b',
          observed_at: '2026-12-20T05:10:00Z',
        }}
        catalog={null}
        activeHost="host-b"
        onManage={vi.fn()}
        loadOf={loadOf}
      />,
    );
    const table = screen.getByRole('table', { name: 'Server inventory' });
    const columns = within(table)
      .getAllByRole('columnheader')
      .map((column) => column.textContent);
    return { columns, cells: within(within(table).getByRole('row', { name: 'node-b' })) };
  }

  it('reads across the columns the table names', () => {
    const asked: string[][] = [];
    const { columns, cells } = row((hosts) => {
      asked.push(hosts);
      return {
        slots: { text: '1 / 8', title: null },
        cpu: { text: '12%', share: 0.12, title: null },
        memory: { text: '18%', share: 0.18, title: null },
        stale: false,
      };
    });
    expect(columns).toEqual([
      'Server',
      'Status',
      'Slots',
      'CPU',
      'Memory',
      'Sandboxes',
      'Lease',
      'Details',
    ]);
    expect(cells.getByRole('rowheader')).toHaveTextContent('node-b');
    expect(cells.getByRole('rowheader')).toHaveTextContent('cloudlab');
    expect(cells.getByRole('rowheader')).toHaveTextContent('Current target');
    expect(cells.getByText('Online')).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '1 / 8' })).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '12%' })).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '18%' })).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '2' })).toBeInTheDocument();
    expect(cells.getByRole('cell', { name: '40m left' })).toBeInTheDocument();
    expect(cells.getByRole('button', { name: 'Manage node-b' })).toBeInTheDocument();
    expect(asked[0]).toContain('host-b');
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
