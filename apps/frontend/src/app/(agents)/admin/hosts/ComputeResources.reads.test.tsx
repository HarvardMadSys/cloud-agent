// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import * as api from '@/lib/api/compute';
import type { ComputeOperation, ComputeServerSnapshot } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { allocationFields, operationFields, renewalPolicy } from '@/test/compute';
import { deferred } from '@/test/deferred';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import ComputeResources from './ComputeResources';

vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeProviders: vi.fn(async () => ({
    providers: [],
    deployment_profiles: [],
    secret_store_configured: true,
  })),
  getComputeConnections: vi.fn(async () => ({ connections: [] })),
  getComputeServers: vi.fn(),
  getComputeOperations: vi.fn(),
  resolveComputeOperation: vi.fn(),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const servers: ComputeServerSnapshot = {
  allocations: [
    {
      ...allocationFields,
      id: 'allocation-1',
      name: 'node-one',
      provider_id: 'existing_ssh',
      connection_id: null,
      state: 'ready',
      external_id: null,
      expires_at: null,
      observed_at: null,
      revision: 1,
      allowed_actions: [],
      blocked_reasons: [],
      nodes: [],
      policy: renewalPolicy(),
    },
  ],
  hosts: [],
  active_host: null,
  observed_at: '2026-12-22T00:00:00Z',
};

it('lists the servers before the operations have answered', async () => {
  const operations = deferred<Awaited<ReturnType<typeof api.getComputeOperations>>>();
  vi.mocked(api.getComputeOperations).mockReturnValueOnce(operations.promise);
  vi.mocked(api.getComputeServers).mockResolvedValueOnce(servers);
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  expect(await screen.findByText('node-one')).toBeVisible();
  await act(async () => operations.resolve({ operations: [] }));
  expect(screen.getByText('node-one')).toBeVisible();
});

it('drops an answer still on its way when another read is refused', async () => {
  const late = deferred<ComputeServerSnapshot>();
  vi.mocked(api.getComputeServers).mockReturnValueOnce(late.promise);
  vi.mocked(api.getComputeOperations).mockRejectedValueOnce(
    new APIError('forbidden', 'Forbidden', 403),
  );
  const onInventory = vi.fn();
  render(<ComputeResources onHostsChanged={vi.fn()} onInventory={onInventory} />);
  await waitFor(() => expect(screen.getByRole('alert')).toBeInTheDocument());
  await act(async () => late.resolve(servers));
  expect(onInventory).not.toHaveBeenCalled();
  expect(screen.queryByText('node-one')).not.toBeInTheDocument();
});

it('says when the servers kept from the last visit were read, when they cannot be read again', async () => {
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [] });
  vi.mocked(api.getComputeServers).mockResolvedValueOnce(servers);
  const visit = render(<ComputeResources onHostsChanged={vi.fn()} />);
  await screen.findByText('node-one');
  await act(async () => {});
  visit.unmount();
  vi.mocked(api.getComputeServers).mockRejectedValueOnce(new Error('Out of reach'));
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  expect(await screen.findByText('Out of reach')).toBeInTheDocument();
  expect(screen.getByText('node-one')).toBeInTheDocument();
  expect(screen.getByText(/^Last updated/)).not.toHaveTextContent('Not observed');
});

it('holds the form of every unknown operation while one is reconciled', async () => {
  const unknown = (id: string): ComputeOperation => ({
    ...operationFields,
    id,
    request_id: `request-${id}`,
    kind: 'acquire',
    allocation_id: 'allocation-1',
    state: 'unknown',
    step: 'creating',
    message: id,
    created_at: '2026-12-22T00:00:00Z',
    updated_at: '2026-12-22T00:00:00Z',
    allowed_actions: ['resolve'],
    blocked_reasons: [],
  });
  vi.mocked(api.getComputeServers).mockResolvedValue(servers);
  vi.mocked(api.getComputeOperations).mockResolvedValue({
    operations: [unknown('first'), unknown('second')],
  });
  const reconciling = held<{ operation: ComputeOperation }>();
  vi.mocked(api.resolveComputeOperation).mockReturnValueOnce(reconciling.promise);
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: /Activity/ }));
  const open = async (index: number) =>
    fireEvent.click((await screen.findAllByRole('button', { name: /acquire · node-one/ }))[index]);
  const adopt = () => screen.getByRole('button', { name: 'Adopt this experiment and continue' });
  await open(0);
  fireEvent.change(screen.getByLabelText('Existing experiment UUID'), {
    target: { value: 'uuid' },
  });
  press(adopt());
  expectWaiting(adopt(), api.resolveComputeOperation);
  fireEvent.click(screen.getByRole('button', { name: 'Back' }));
  await open(1);
  press(adopt());
  expectWaiting(adopt(), api.resolveComputeOperation);
  await reconciling.answer({ operation: { ...unknown('first'), state: 'pending' } });
  expectReady(adopt());
});

it('cancels a move kept from the last visit only for the reason it shows', async () => {
  const waiting: ComputeOperation = {
    ...operationFields,
    id: 'move-1',
    request_id: 'request-1',
    kind: 'rotate',
    allocation_id: 'allocation-1',
    state: 'waiting',
    step: 'draining',
    message: 'Waiting for the running turns.',
    created_at: '2026-12-22T00:00:00Z',
    updated_at: '2026-12-22T00:00:00Z',
    allowed_actions: ['cancel'],
    cancel_acknowledgement: null,
    blocked_reasons: [],
  };
  const stopped: ComputeOperation = {
    ...waiting,
    state: 'blocked',
    message: 'The old server ended.',
    cancel_acknowledgement: 'source_ended_copy_kept',
  };
  const cancelled = { ...stopped, state: 'cancelled' as const, allowed_actions: [] };
  vi.mocked(api.getComputeServers).mockResolvedValue(servers);
  vi.mocked(api.getComputeOperations).mockResolvedValueOnce({ operations: [waiting] });
  const visit = render(<ComputeResources onHostsChanged={vi.fn()} />);
  await screen.findByRole('button', { name: /Activity.*1 active/ });
  await act(async () => {});
  visit.unmount();

  // The next visit shows the kept move. Its own read is slow, and was answered before the move
  // stopped.
  const late = deferred<Awaited<ReturnType<typeof api.getComputeOperations>>>();
  vi.mocked(api.getComputeOperations)
    .mockReturnValueOnce(late.promise)
    .mockResolvedValue({ operations: [stopped] });
  const refusal = 'Cancelling the move deletes that copy.';
  const detail = { code: 'rotation_copy_unacknowledged', message: refusal };
  const send = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ detail }, { status: 409 }))
    .mockResolvedValueOnce(Response.json({ operation: cancelled }, { status: 202 }));
  vi.stubGlobal('fetch', send);
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: /Activity.*1 active/ }));
  fireEvent.click(screen.getByRole('button', { name: /rotate · node-one · waiting/ }));
  const cancel = () => fireEvent.click(screen.getByRole('button', { name: 'Cancel operation' }));
  const sent = (call: number) => JSON.parse(send.mock.calls[call][1].body);

  cancel();
  expect(await screen.findByText(refusal)).toBeInTheDocument();
  expect(sent(0)).toEqual({});
  expect(await screen.findByText('rotate: blocked')).toBeInTheDocument();
  await act(async () => late.resolve({ operations: [waiting] }));
  expect(screen.getByText('rotate: blocked')).toBeInTheDocument();

  cancel();
  expect(send).toHaveBeenCalledOnce();
  expect(screen.getByRole('dialog', { name: /delete the copy/ })).toHaveTextContent(
    'The old server has ended.',
  );
  vi.mocked(api.getComputeOperations).mockResolvedValue({ operations: [cancelled] });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel move and delete copy' }));
  expect(await screen.findByText('rotate: cancelled')).toBeInTheDocument();
  expect(sent(1)).toEqual({ acknowledged_reason: 'source_ended_copy_kept' });
});

/** One operation of `allocation-1`, open for a retry unless it succeeded. */
function ended(id: string, change: Partial<ComputeOperation>): ComputeOperation {
  return {
    ...operationFields,
    id,
    request_id: id,
    kind: 'extend',
    allocation_id: 'allocation-1',
    state: 'blocked',
    step: 'extension_rejected',
    message: 'CloudLab rejected the request',
    created_at: '2026-12-26T01:11:00Z',
    updated_at: '2026-12-26T01:11:00Z',
    allowed_actions: change.state === 'succeeded' ? [] : ['retry', 'cancel'],
    blocked_reasons: [{ code: 'request_rejected', message: 'CloudLab rejected the request' }],
    ...change,
  };
}

it('counts a renewal that is refused again and again as one', async () => {
  vi.mocked(api.getComputeServers).mockResolvedValueOnce(servers);
  vi.mocked(api.getComputeOperations).mockResolvedValueOnce({
    operations: [
      ended('renew:allocation-1:1798336500:1:3', { message: 'Refused a third time' }),
      ended('renew:allocation-1:1798336500:1:2', { message: 'Refused a second time' }),
      ended('asked-by-an-administrator', { message: 'Refused an administrator' }),
      ended('renew:allocation-1:1798336500:1', { message: 'Refused a first time' }),
      ended('renew:allocation-1:1798250100:2', { state: 'unknown', message: 'Still unanswered' }),
      ended('renew:allocation-1:1798250100:1', { state: 'succeeded', message: 'Extended before' }),
    ],
  });
  render(<ComputeResources onHostsChanged={vi.fn()} />);
  press(await screen.findByRole('button', { name: /Activity.*3 active/ }));
  expect(screen.getByText('Still unanswered')).toBeVisible();
  expect(screen.getByText('Refused a third time')).toBeVisible();
  expect(screen.getByText('Refused an administrator')).toBeVisible();
  press(screen.getByRole('button', { name: 'Show recent operations' }));
  expect(screen.getByText('Extended before')).toBeVisible();
  expect(screen.queryByText(/a (first|second) time/)).toBeNull();
});
