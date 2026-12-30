// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import { contractValues } from '@/lib/api/__tests__/contract';
import type { ComputeAllocation, RetirementImpact } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { typeServerName } from '@/test/compute';
import { deferred } from '@/test/deferred';

import { emptyAdminAnswers } from '../../adminKept';
import { operation } from '../../hosts/computeTestFixtures';
import { managed } from '../poolTestFixtures';
import { ReleaseServer } from './ReleaseServer';
import { WAITS } from './releaseWaits';

vi.mock('@/lib/api/compute', { spy: true });
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin',
}));

const read = vi.mocked(api.getRetirementImpact);
const retire = vi.mocked(api.retireComputeAllocation);
const operations = vi.mocked(api.getComputeOperations);

function impact(over: Partial<RetirementImpact> = {}): RetirementImpact {
  return {
    allocation_id: 'resource-a',
    revision: 7,
    nodes: [{ id: 'node-a', name: 'node 1', hosts: ['runner-a'] }],
    hosts: ['runner-a'],
    active_attempts: 1,
    retained_groups: 2,
    global_active_host: null,
    allowed_actions: ['retire'],
    blocked_reasons: [{ code: 'inventory_unverified', message: 'inventory unverified' }],
    ...over,
  };
}

function open(over: Partial<ComputeAllocation> = {}) {
  const calls = {
    onOperation: vi.fn(),
    onHistory: vi.fn(),
    onDenied: vi.fn(),
    onClose: vi.fn(),
  };
  const allocation = managed(over);
  render(
    <ReleaseServer allocation={allocation} source="CloudLab" sandboxes={2} turns={1} {...calls} />,
  );
  typeServerName(screen.getByRole('dialog'), allocation.name);
  return calls;
}
const button = () => screen.getByRole('button', { name: 'Release' });

beforeEach(() => {
  read.mockReset().mockResolvedValue(impact());
  retire.mockReset();
  operations.mockReset().mockResolvedValue({ operations: [] });
});
afterEach(() => {
  cleanup();
  emptyAdminAnswers();
});

describe('the release of a server', () => {
  it('lists what is on it and releases what was read, once its name is typed', async () => {
    const asked = operation({ kind: 'retire' });
    retire.mockResolvedValue({ operation: asked });
    const { onOperation } = open();
    expect(button()).toBeDisabled();
    expect(button()).toHaveClass('ui-button-danger');
    await waitFor(() => expect(button()).toBeEnabled());
    expect(screen.getByText('1, waited for')).toBeInTheDocument();
    expect(screen.getByText('2, have to go first')).toBeInTheDocument();
    expect(screen.getByText(/first searches it for sandboxes/)).toBeInTheDocument();
    fireEvent.click(button());
    await waitFor(() => expect(onOperation).toHaveBeenCalledWith(asked));
    expect(retire).toHaveBeenCalledExactlyOnceWith('resource-a', {
      request_id: expect.any(String),
      expected_revision: 7,
    });
  });

  it('waits for a new answer when it is opened again, also when that read fails', async () => {
    open();
    await waitFor(() => expect(button()).toBeEnabled());
    cleanup();

    const again = deferred<RetirementImpact>();
    read.mockReturnValue(again.promise);
    open();
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect(button()).toBeDisabled();
    again.reject(new Error('No answer'));
    expect(await screen.findByText('No answer')).toBeInTheDocument();
    expect(button()).toBeDisabled();
  });

  it('leaves the page when the account may no longer administer', async () => {
    read.mockRejectedValue(new APIError('forbidden', 'Forbidden', 403));
    const { onDenied } = open();
    await waitFor(() => expect(onDenied).toHaveBeenCalled());
  });

  it('says what it waits for, and is not offered when the control plane refuses it', async () => {
    read.mockResolvedValue(
      impact({
        allowed_actions: [],
        global_active_host: 'runner-a',
        blocked_reasons: [{ code: 'forks_present', message: 'forks present' }],
      }),
    );
    open();
    expect(await screen.findByRole('alert')).toHaveTextContent('It cannot be released now.');
    expect(screen.getByText(/new sandboxes start on runner-a/)).toBeInTheDocument();
    expect(screen.getByText(/A Fork from one of its sandboxes/)).toBeInTheDocument();
    expect(button()).toBeDisabled();
  });

  it('has words for every code that the server can send', () => {
    expect(Object.keys(WAITS).sort()).toEqual(contractValues('ComputeReleaseBlock', 'code').sort());
  });

  it('names a code that it does not know', async () => {
    const reasons = [
      { code: 'moon_phase', message: 'moon phase' },
      { code: 'observation_stale', message: 'observation stale' },
    ] as RetirementImpact['blocked_reasons'];
    read.mockResolvedValue(impact({ blocked_reasons: reasons }));
    open();
    expect(await screen.findByText(/cannot name.* calls it moon_phase\.$/)).toBeInTheDocument();
    expect(screen.getByText(/not read in the last 5 minutes/)).toBeInTheDocument();
  });

  it('can be read again when what is on it could not be', async () => {
    read.mockRejectedValueOnce(new Error('Gateway down'));
    open();
    expect(await screen.findByRole('alert')).toHaveTextContent('Gateway down');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(button()).toBeEnabled());
  });

  it('reads a server that changed again, and asks anew', async () => {
    retire.mockRejectedValueOnce(new APIError('revision_conflict', 'The resource changed', 409));
    const { onOperation } = open();
    await waitFor(() => expect(button()).toBeEnabled());
    read.mockResolvedValue(impact({ revision: 8 }));
    fireEvent.click(button());
    await waitFor(() => expect(read).toHaveBeenCalledTimes(2));
    expect(screen.getByRole('alert')).toHaveTextContent('The resource changed');
    retire.mockResolvedValue({ operation: operation() });
    await waitFor(() => {
      fireEvent.click(button());
      expect(onOperation).toHaveBeenCalled();
    });
    const [first, second] = retire.mock.calls.map(([, body]) => body);
    expect(second.expected_revision).toBe(8);
    expect(second.request_id).not.toBe(first.request_id);
  });

  it('finds the release it started when the answer was lost', async () => {
    let id = '';
    retire.mockImplementation(async (_, body) => {
      id = body.request_id;
      throw new Error('Connection lost');
    });
    operations.mockImplementation(async () => ({ operations: [operation({ request_id: id })] }));
    const { onOperation } = open();
    await waitFor(() => expect(button()).toBeEnabled());
    fireEvent.click(button());
    await waitFor(() => expect(onOperation).toHaveBeenCalled());
  });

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
    open({ rotation: { enabled: true, decide_at: null, replace_after: null, last } });
    const told = screen.queryAllByText(/the replacement stays as a server of its own/);
    expect(told).toHaveLength(notes);
    // A rollback that failed may have started Docker there again.
    for (const note of told) {
      expect(note).toHaveTextContent('Once the release has started, the move cannot be retried.');
      expect(note).toHaveTextContent('if the move stopped Docker here, start it again');
    }
  });
});
