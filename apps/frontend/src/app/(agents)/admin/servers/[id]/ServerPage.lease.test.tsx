// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import * as api from '@/lib/api/compute';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { renewalPolicy } from '@/test/compute';
import { held } from '@/test/heldRequest';

import { operation } from '../../hosts/computeTestFixtures';
import { dateTime } from '../../shared';
import {
  answerPool,
  host,
  managed,
  mocked,
  pool,
  resetCalls,
  setDocumentHidden,
} from '../poolTestFixtures';
import { openServer, serverShown } from './serverPageTestFixtures';

const toast = vi.hoisted(() => ({ success: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const NAME = 'CloudLab experiment';
const NOW = Date.UTC(2026, 11, 29, 12);
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const iso = (time: number) => new Date(time).toISOString();
const ENDS = NOW + 3 * DAY + HOUR;

const extend = vi.mocked(api.extendComputeAllocation);
const operations = vi.mocked(api.getComputeOperations);
const asked = (over: Partial<ComputeOperation> = {}) =>
  operation({ id: 'asked', kind: 'extend', state: 'pending', allowed_actions: [], ...over });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'], now: NOW });
  resetCalls();
  toast.success.mockReset();
  extend.mockReset().mockResolvedValue({ operation: asked() });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

async function openLease(over: Partial<ComputeAllocation> = {}) {
  answerPool(pool([host()]), [
    managed({
      expires_at: iso(ENDS),
      policy: renewalPolicy({ reason: 'Course project' }),
      ...over,
    }),
  ]);
  const page = openServer('resource-a', 'lease');
  await serverShown(NAME);
  return page;
}

const fact = (label: string) =>
  within(screen.getByLabelText('Lease', { selector: 'dl' })).queryByText(label, { selector: 'dt' })
    ?.nextElementSibling;

describe('the facts of a lease', () => {
  const automatic = {
    management_mode: 'manage',
    policy: renewalPolicy({ enabled: true }),
  } as const;

  it('say when it ends, how long that is, what renews it and when that was last asked', async () => {
    operations.mockResolvedValue({
      operations: [asked({ state: 'succeeded', created_at: iso(NOW - DAY) })],
    });
    await openLease(automatic);
    expect(fact('Ends')).toHaveTextContent(dateTime(iso(ENDS)));
    expect(fact('Time left')).toHaveTextContent('3 days');
    expect(fact('Renewal')).toHaveTextContent('Automatic');
    expect(fact('Last asked')).toHaveTextContent(`${dateTime(iso(NOW - DAY))}Done`);
    fireEvent.click(within(fact('Last asked') as HTMLElement).getByRole('button'));
    expect(screen.getByRole('dialog', { name: `Renew the lease, ${NAME}` })).toBeInTheDocument();
  });

  it('say that the last renewal was refused', async () => {
    operations.mockResolvedValue({ operations: [asked({ state: 'failed' })] });
    await openLease(automatic);
    expect(fact('Renewal')).toHaveTextContent('Refused');
    expect(fact('Last asked')).toHaveTextContent('Failed');
  });

  it('claim neither a renewal nor a request that could not be read', async () => {
    operations.mockRejectedValue(new APIError('SERVER_ERROR', 'HTTP 500: ', 500));
    await openLease(automatic);
    expect(fact('Renewal')).toHaveTextContent('Could not be read');
    expect(fact('Last asked')).toHaveTextContent('Could not be read');
  });

  it('wait for the operations before they say either', async () => {
    vi.useFakeTimers({ now: NOW });
    operations.mockReturnValue(held<{ operations: ComputeOperation[] }>().promise);
    const page = openLease(automatic);
    // The page itself waits a moment for them.
    await act(() => vi.advanceTimersByTimeAsync(3_000));
    await page;
    expect(fact('Ends')).toHaveTextContent(dateTime(iso(ENDS)));
    expect(fact('Renewal')).toHaveTextContent(/^$/);
    expect(fact('Last asked')).toHaveTextContent(/^$/);
  });

  it('leave out what there is none of', async () => {
    await openLease({
      expires_at: null,
      rotation: {
        enabled: false,
        decide_at: iso(NOW + DAY),
        replace_after: iso(NOW + 2 * DAY),
        last: null,
      },
    });
    expect(fact('Ends')).toHaveTextContent('Not reported');
    expect(fact('Renewal')).toHaveTextContent('Not automatic');
    for (const label of [
      'Time left',
      'Last asked',
      'Renewed or replaced from',
      'Replaced after',
      'Last move',
    ])
      expect(fact(label)).toBeUndefined();
  });

  it('say that nobody manages the lease of a machine added by its address', async () => {
    await openLease({ expires_at: null, provider_id: 'existing_ssh' });
    expect(fact('Ends')).toHaveTextContent('Not managed');
  });

  it('say when the server is replaced, and how the last move went', async () => {
    const last = { id: 'move', step: 'moving', updated_at: iso(NOW), completed_at: null };
    await openLease({
      rotation: {
        enabled: true,
        decide_at: iso(NOW + DAY),
        replace_after: iso(NOW + 2 * DAY),
        last: { ...last, state: 'blocked', message: 'No node is free.' },
      },
    });
    expect(fact('Renewed or replaced from')).toHaveTextContent(dateTime(iso(NOW + DAY)));
    expect(fact('Replaced after')).toHaveTextContent(dateTime(iso(NOW + 2 * DAY)));
    expect(fact('Last move')).toHaveTextContent('Needs attention · No node is free.');
  });
});

describe('Extend now', () => {
  async function openDialog(over?: Partial<ComputeAllocation>) {
    await openLease(over);
    fireEvent.click(screen.getByRole('button', { name: 'Extend now' }));
    return within(screen.getByRole('dialog', { name: `Extend the lease of ${NAME}` }));
  }
  type Dialog = Awaited<ReturnType<typeof openDialog>>;
  const type = (dialog: Dialog, label: string, value: string) =>
    fireEvent.change(dialog.getByLabelText(label), { target: { value } });
  const ask = (dialog: Dialog) =>
    fireEvent.click(dialog.getByRole('button', { name: 'Ask for it' }));

  it('asks for a week more than the present end, with the saved reason', async () => {
    const dialog = await openDialog();
    operations.mockResolvedValue({ operations: [asked()] });
    expect(dialog.getByLabelText('By')).toHaveValue('7');
    expect(dialog.getByLabelText('By')).toHaveAccessibleDescription(
      `New end ${dateTime(iso(ENDS + 7 * DAY))}`,
    );
    ask(dialog);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(extend).toHaveBeenCalledExactlyOnceWith('resource-a', {
      request_id: expect.any(String),
      target_expires_at: iso(ENDS + 7 * DAY),
      reason: 'Course project',
    });
    expect(toast.success).toHaveBeenCalledExactlyOnceWith('Asked for 7 more days');
    expect(fact('Last asked')).toHaveTextContent('Queued');
  });

  it('shows the new end as it is typed', async () => {
    const dialog = await openDialog();
    type(dialog, 'By', '2');
    expect(dialog.getByLabelText('By')).toHaveAccessibleDescription(
      `New end ${dateTime(iso(ENDS + 2 * DAY))}`,
    );
  });

  it.each([
    ['is not known', null],
    ['has passed', iso(NOW - DAY)],
  ])('counts from now where the present end %s', async (_, expires_at) => {
    const dialog = await openDialog({ expires_at });
    const opened = Date.now();
    vi.setSystemTime(opened + HOUR);
    ask(dialog);
    await waitFor(() => expect(extend).toHaveBeenCalledOnce());
    expect(extend.mock.calls[0][1].target_expires_at).toBe(iso(opened + 7 * DAY));
  });

  it.each([
    ['0', 'Enter a number above 0'],
    ['a week', 'Enter a number above 0'],
    ['9999999', 'This is too far ahead'],
  ])('refuses %s', async (typed, words) => {
    const dialog = await openDialog();
    type(dialog, 'By', typed);
    expect(dialog.getByLabelText('By')).toHaveAccessibleDescription(words);
    expect(dialog.getByRole('button', { name: 'Ask for it' })).toBeDisabled();
  });

  it('needs an amount and a reason', async () => {
    const dialog = await openDialog({ policy: renewalPolicy() });
    const button = dialog.getByRole('button', { name: 'Ask for it' });
    expect(button).toBeDisabled();
    type(dialog, 'Reason', 'Course project');
    expect(button).toBeEnabled();
    type(dialog, 'By', '');
    expect(button).toBeDisabled();
  });

  it('says why it was refused, and keeps what was typed', async () => {
    extend.mockRejectedValue(new APIError('unmanaged_scope', 'Nothing renews this lease.', 409));
    const dialog = await openDialog();
    type(dialog, 'Reason', 'A longer course');
    ask(dialog);
    expect(await dialog.findByRole('alert')).toHaveTextContent('Nothing renews this lease.');
    expect(dialog.getByLabelText('Reason')).toHaveValue('A longer course');
    expect(toast.success).not.toHaveBeenCalled();
    type(dialog, 'Reason', 'A course');
    expect(dialog.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('is asked once more for the same end, until something is changed', async () => {
    extend.mockRejectedValue(new APIError('NETWORK_ERROR', 'Failed to fetch'));
    const dialog = await openDialog();
    ask(dialog);
    await dialog.findByRole('alert');
    // The first request went through after all, and moved the end that the page shows.
    answerPool(pool([host()]), [
      managed({ expires_at: iso(ENDS + 7 * DAY), policy: renewalPolicy({ reason: 'Other' }) }),
    ]);
    setDocumentHidden(false);
    vi.setSystemTime(Date.now() + 10_000);
    fireEvent(document, new Event('visibilitychange'));
    await waitFor(() => expect(fact('Ends')).toHaveTextContent(dateTime(iso(ENDS + 7 * DAY))));
    ask(dialog);
    await waitFor(() => expect(extend).toHaveBeenCalledTimes(2));
    expect(extend.mock.calls[1]).toEqual(extend.mock.calls[0]);
    await dialog.findByRole('alert');
    type(dialog, 'By', '1');
    ask(dialog);
    await waitFor(() => expect(extend).toHaveBeenCalledTimes(3));
    expect(extend.mock.calls[2][1].request_id).not.toBe(extend.mock.calls[0][1].request_id);
  });

  it('holds the dialog while the request is out', async () => {
    const request = held<{ operation: ComputeOperation }>();
    extend.mockReturnValue(request.promise);
    const dialog = await openDialog();
    ask(dialog);
    ask(dialog);
    expect(dialog.getByLabelText('By')).toBeDisabled();
    expect(extend).toHaveBeenCalledOnce();
    await request.answer({ operation: asked() });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('reads the hosts again when what it asked for is done by the first look', async () => {
    extend.mockImplementation(async () => {
      operations.mockResolvedValue({ operations: [asked({ state: 'succeeded' })] });
      return { operation: asked() };
    });
    const dialog = await openDialog();
    await waitFor(() => expect(mocked.list).toHaveBeenCalled());
    const reads = mocked.list.mock.calls.length;
    ask(dialog);
    await waitFor(() => expect(mocked.list.mock.calls.length).toBeGreaterThan(reads));
  });

  it('is offered only where the server allows it', async () => {
    await openLease({ allowed_actions: ['policy'] });
    expect(screen.queryByRole('button', { name: 'Extend now' })).not.toBeInTheDocument();
  });
});
