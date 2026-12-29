// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { setComputePolicy, type ComputeAllocation } from '@/lib/api/compute';
import { allocationFields, nodeAddress, renewalPolicy } from '@/test/compute';

import { openAbout } from '../aboutTestFixtures';
import ComputeResourcePanel from './ComputeResourcePanel';

vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  setComputePolicy: vi.fn(),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const TIMING = 'Expiry timing and provider parameter';

function allocation(policy: Partial<ComputeAllocation['policy']> = {}): ComputeAllocation {
  return {
    ...allocationFields,
    id: 'resource-a',
    name: 'CloudLab experiment',
    provider_id: 'cloudlab',
    connection_id: 'cloudlab-account',
    ssh_connection_id: 'ssh-account',
    state: 'ready',
    external_id: 'experiment-a',
    expires_at: '2026-10-05T08:00:00Z',
    observed_at: '2026-10-04T08:00:00Z',
    revision: 2,
    allowed_actions: ['policy'],
    blocked_reasons: [],
    nodes: [{ ...nodeAddress, id: 'node-a', name: 'node 1', hosts: ['host-a'] }],
    policy: renewalPolicy(policy),
  };
}

function renderPanel(resource: ComputeAllocation) {
  vi.mocked(setComputePolicy).mockImplementation(async (_id, policy) => ({
    allocation: { ...resource, policy, revision: 3 },
  }));
  render(
    <ComputeResourcePanel
      section="lease"
      allocation={resource}
      onSaved={vi.fn()}
      onOperation={vi.fn()}
    />,
  );
  return screen.getByRole('group', { name: TIMING });
}

describe('releasing a server whose Host was moving', () => {
  it.each([
    ['blocked', 1],
    ['succeeded', 0],
  ])('says what becomes of a %s move', (state, notes) => {
    const last = {
      id: 'move-a',
      state,
      step: 'rolling_back',
      message: 'The Host could not be restarted on its original node.',
      updated_at: '2026-10-04T08:00:00Z',
      completed_at: null,
    };
    const resource = {
      ...allocation(),
      allowed_actions: ['retire' as const],
      rotation: { enabled: true, decide_at: null, replace_after: null, last },
    };
    render(
      <ComputeResourcePanel
        section="retire"
        allocation={resource}
        onSaved={vi.fn()}
        onOperation={vi.fn()}
      />,
    );
    const told = screen.queryAllByText(/the replacement stays as a server of its own/);
    expect(told).toHaveLength(notes);
    // A rollback that failed may have started Docker there again.
    for (const note of told) {
      expect(note).toHaveTextContent('Once the release has started, the move cannot be retried.');
      expect(note).toHaveTextContent('if the move stopped Docker here, start it again');
    }
  });
});

describe('renewal timing fields', () => {
  it('shows every timing field directly under a descriptive heading with its saved value, and blocks saving while a required one is empty', () => {
    const group = renderPanel(allocation({ move_out_before_seconds: 5400 }));
    expect(group.closest('details')).toBeNull();
    expect(screen.queryByText('Advanced timing')).not.toBeInTheDocument();
    const fields = [
      ['Stop new sandboxes before expiry (minutes)', 30],
      ['Stop all new turns before expiry (minutes)', 5],
      ['Move sandboxes to other servers before expiry (minutes, 0 = never)', 90],
    ] as const;
    for (const [label, minutes] of fields) {
      const input = within(group).getByLabelText(label);
      expect(input).toBeVisible();
      expect(input).toHaveValue(minutes);
      expect(input).toBeRequired();
    }
    const binding = within(group).getByLabelText('Node type parameter of the provider profile');
    expect(binding).toBeVisible();
    expect(binding).toHaveValue('phystype');
    expect(binding).toBeRequired();
    fireEvent.change(binding, { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save renewal policy' }));
    expect(setComputePolicy).not.toHaveBeenCalled();
  });

  it('keeps the move-out default and hides it while node replacement handles expiry', () => {
    const group = renderPanel(allocation());
    const moveOut = within(group).getByLabelText(
      'Move sandboxes to other servers before expiry (minutes, 0 = never)',
    );
    expect(moveOut).toHaveValue(120);
    fireEvent.click(screen.getByLabelText('Request renewal automatically'));
    fireEvent.click(screen.getByRole('checkbox', { name: /Replace the server when renewal/ }));
    expect(
      within(group).queryByLabelText(
        'Move sandboxes to other servers before expiry (minutes, 0 = never)',
      ),
    ).not.toBeInTheDocument();
    expect(
      within(group).getByLabelText('Stop new sandboxes before expiry (minutes)'),
    ).toBeVisible();
  });

  it('saves edited timing as seconds with the rest of the policy', async () => {
    const resource = allocation();
    const group = renderPanel(resource);
    fireEvent.change(within(group).getByLabelText('Stop new sandboxes before expiry (minutes)'), {
      target: { value: '45' },
    });
    fireEvent.change(within(group).getByLabelText('Stop all new turns before expiry (minutes)'), {
      target: { value: '10' },
    });
    fireEvent.change(
      within(group).getByLabelText(
        'Move sandboxes to other servers before expiry (minutes, 0 = never)',
      ),
      { target: { value: '0' } },
    );
    fireEvent.change(within(group).getByLabelText('Node type parameter of the provider profile'), {
      target: { value: 'hardware' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save renewal policy' }));
    await waitFor(() =>
      expect(setComputePolicy).toHaveBeenCalledWith(
        resource.id,
        {
          ...resource.policy,
          stop_new_groups_before_seconds: 2700,
          stop_claims_before_seconds: 600,
          move_out_before_seconds: 0,
          node_type_binding: 'hardware',
        },
        2,
        undefined,
      ),
    );
  });
});

describe('provider check interval', () => {
  const renderDetails = (seconds: number) =>
    render(
      <ComputeResourcePanel
        section="details"
        allocation={{ ...allocation(), check_interval_seconds: seconds }}
        onSaved={vi.fn()}
        onOperation={vi.fn()}
      />,
    );

  it('names the interval in whole units, hourly while the account is rejected', () => {
    renderDetails(3600);
    expect(openAbout('Resource')).toHaveTextContent('Read from the provider about every hour.');
    cleanup();
    renderDetails(120);
    expect(openAbout('Resource')).toHaveTextContent(
      'Read from the provider about every 2 minutes.',
    );
  });
});
