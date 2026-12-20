// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ComputeAllocation } from '@/lib/api/compute';

import ComputeServerList from './ComputeServerList';

afterEach(() => cleanup());

function creating(over: Partial<ComputeAllocation> = {}): ComputeAllocation {
  return {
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
  return within(screen.getByRole('list', { name: 'Server inventory' }));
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
