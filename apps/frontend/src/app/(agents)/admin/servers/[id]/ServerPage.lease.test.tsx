// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getConfiguration } from '@/lib/api/adminConfiguration';
import * as api from '@/lib/api/compute';
import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';
import { APIError } from '@/lib/utils/errors';
import { renewalPolicy } from '@/test/compute';
import { held } from '@/test/heldRequest';
import { configurationOf } from '@/test/settings';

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
import { localMinute } from './extension';
import type { ServerTab } from '../../serverName';
import { openServer, serverShown } from './serverPageTestFixtures';

const toast = vi.hoisted(() => ({ success: vi.fn(), remove: vi.fn() }));
vi.mock('react-hot-toast', () => ({ default: toast }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn(), replace: vi.fn() }) }));
vi.mock('@/components/providers', () => ({
  useAuth: () => ({ state: { user: { id: 'admin' } } }),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/admin', { spy: true });
vi.mock('@/lib/api/adminConfiguration', { spy: true });
vi.mock('@/lib/api/compute', { spy: true });

const NAME = 'CloudLab experiment';
const NOW = Date.UTC(2026, 11, 29, 12);
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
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
  vi.mocked(getConfiguration).mockResolvedValue(configurationOf());
  extend.mockReset().mockResolvedValue({ operation: asked() });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

async function openLease(
  over: Partial<ComputeAllocation> = {},
  page = 'resource-a',
  tab: ServerTab = 'lease',
) {
  answerPool(pool([host()]), [
    managed({
      expires_at: iso(ENDS),
      policy: renewalPolicy({ reason: 'Course project' }),
      ...over,
    }),
  ]);
  const shown = openServer(page, tab);
  await serverShown(NAME);
  return shown;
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

  it.each([
    [
      'the provider refuses the account',
      { blocked_reasons: [{ code: 'credential_rejected', message: 'Save a working one.' }] },
    ],
    ['the provider has not confirmed the end', { expiration_known: false }],
  ])('say why a lease that renews itself is not asked for: %s', async (why, over) => {
    await openLease({ ...automatic, ...over });
    expect(fact('Renewal')).toHaveTextContent(`Paused, ${why}`);
    expect(fact('Renewal')).toHaveClass('text-status-warning');
    cleanup();
    // Nothing would be asked for this one anyway.
    await openLease(over);
    expect(fact('Renewal')).toHaveTextContent('Not automatic');
  });

  it('lead to the account whose token is needed before the lease is renewed again', async () => {
    const waiting = {
      ...automatic,
      expires_at: iso(NOW + 30 * DAY),
      connection_id: 'main',
      blocked_reasons: [{ code: 'credential_address_changed', message: 'Enter it again.' }],
    };
    await openLease(waiting);
    const renewal = fact('Renewal') as HTMLElement;
    expect(renewal).toHaveTextContent('Paused, its CloudLab account needs its token again');
    expect(renewal).toHaveClass('text-status-warning');
    expect(within(renewal).getByRole('link', { name: 'Open the account' })).toHaveAttribute(
      'href',
      '/admin/settings/servers/cloud-accounts?edit=main',
    );
    cleanup();
    await openLease(waiting, 'resource-a', 'overview');
    expect(screen.getByText('Enter it again.')).toBeInTheDocument();
    expect(screen.getByText(/Its lease is not renewed until then/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open the account' })).toBeInTheDocument();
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
  async function openDialog(over?: Partial<ComputeAllocation>, page?: string) {
    await openLease(over, page);
    fireEvent.click(screen.getByRole('button', { name: 'Extend now' }));
    return within(screen.getByRole('dialog', { name: `Extend the lease of ${NAME}` }));
  }
  type Dialog = Awaited<ReturnType<typeof openDialog>>;
  const type = (dialog: Dialog, label: string, value: string) =>
    fireEvent.change(dialog.getByLabelText(label), { target: { value } });
  const ask = (dialog: Dialog) =>
    fireEvent.click(dialog.getByRole('button', { name: 'Request extension' }));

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
    expect(dialog.getByRole('button', { name: 'Request extension' })).toBeDisabled();
  });

  it('needs an amount and a reason', async () => {
    const dialog = await openDialog({ policy: renewalPolicy() });
    const button = dialog.getByRole('button', { name: 'Request extension' });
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

  function readAgain() {
    setDocumentHidden(false);
    vi.setSystemTime(Date.now() + 10_000);
    fireEvent(document, new Event('visibilitychange'));
  }
  /** The end that the page shows once it has read the servers again. */
  async function endMovesTo(end: number, over: Partial<ComputeAllocation> = {}) {
    answerPool(pool([host()]), [
      managed({
        expires_at: iso(end),
        policy: renewalPolicy({ reason: 'Course project' }),
        ...over,
      }),
    ]);
    readAgain();
    await waitFor(() => expect(fact('Ends')).toHaveTextContent(dateTime(iso(end))));
  }
  const reopen = () => {
    fireEvent.click(screen.getByRole('button', { name: 'Extend now' }));
    return within(screen.getByRole('dialog', { name: `Extend the lease of ${NAME}` }));
  };
  const close = (dialog: Dialog) => fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
  const button = (dialog: Dialog) => dialog.getByRole('button', { name: 'Request extension' });
  const chooseUnit = async (dialog: Dialog, name: string) => {
    fireEvent.click(dialog.getByRole('combobox', { name: 'Unit of the extension' }));
    fireEvent.click(await screen.findByRole('option', { name }));
  };

  describe('after an answer that was lost', () => {
    async function loseTheAnswer(over?: Partial<ComputeAllocation>, page?: string) {
      extend.mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'Failed to fetch'));
      const dialog = await openDialog(over, page);
      type(dialog, 'By', '3');
      ask(dialog);
      await dialog.findByRole('alert');
      return dialog;
    }
    const moved = (end: number) =>
      `The end of the lease moved to ${dateTime(iso(end))}, and the answer to the last request did not come.`;

    it('repeats the same request, and makes a new one once something is changed', async () => {
      extend.mockRejectedValue(new APIError('NETWORK_ERROR', 'Failed to fetch'));
      const dialog = await loseTheAnswer();
      // The error says it already.
      expect(dialog.queryByText(/^No answer came/)).not.toBeInTheDocument();
      ask(dialog);
      await waitFor(() => expect(extend).toHaveBeenCalledTimes(2));
      expect(extend.mock.calls[1]).toEqual(extend.mock.calls[0]);
      await dialog.findByRole('alert');
      type(dialog, 'Reason', 'Another course');
      ask(dialog);
      await waitFor(() => expect(extend).toHaveBeenCalledTimes(3));
      const [first, , third] = extend.mock.calls.map(([, request]) => request);
      expect(third).toEqual({
        request_id: expect.any(String),
        target_expires_at: iso(ENDS + 3 * DAY),
        reason: 'Another course',
      });
      expect(third.request_id).not.toBe(first.request_id);
    });

    it('adds no days twice when the request had arrived, with the dialog still open', async () => {
      const dialog = await loseTheAnswer();
      type(dialog, 'Reason', 'Another course');
      await endMovesTo(ENDS + 3 * DAY);
      expect(dialog.getByRole('status')).toHaveTextContent(moved(ENDS + 3 * DAY));
      expect(dialog.queryByRole('alert')).not.toBeInTheDocument();
      expect(dialog.getByLabelText('By')).toHaveValue('');
      expect(dialog.getByLabelText('Reason')).toHaveValue('Another course');
      expect(button(dialog)).toBeDisabled();
      // The first press after a change sends nothing in any case.
      for (let press = 0; press < 2; press += 1)
        fireEvent.submit(dialog.getByLabelText('By').closest('form') as HTMLFormElement);
      expect(extend).toHaveBeenCalledOnce();
      // More of it is another choice.
      type(dialog, 'By', '1');
      ask(dialog);
      await waitFor(() => expect(extend).toHaveBeenCalledTimes(2));
      expect(extend.mock.calls[1][1].target_expires_at).toBe(iso(ENDS + 4 * DAY));
      expect(extend.mock.calls[1][1].request_id).not.toBe(extend.mock.calls[0][1].request_id);
    });

    it('adds no days twice when the request had arrived and the dialog is opened again', async () => {
      close(await loseTheAnswer());
      await endMovesTo(ENDS + 3 * DAY);
      const again = reopen();
      expect(again.getByRole('status')).toHaveTextContent(moved(ENDS + 3 * DAY));
      expect(again.getByLabelText('By')).toHaveValue('');
      expect(button(again)).toBeDisabled();
      expect(extend).toHaveBeenCalledOnce();
      close(again);
      // It was said, and the next request is one like any other.
      const later = reopen();
      expect(later.getByRole('status')).toBeEmptyDOMElement();
      expect(later.getByLabelText('By')).toHaveValue('7');
    });

    it('does not say that the request moved the end, which something else may have', async () => {
      close(await loseTheAnswer());
      await endMovesTo(ENDS + HOUR);
      const again = reopen();
      expect(again.getByRole('status').textContent).toBe(moved(ENDS + HOUR));
      expect(again.getByLabelText('By')).toHaveValue('');
    });

    it('offers the same request again while nothing tells that it arrived', async () => {
      close(await loseTheAnswer());
      const again = reopen();
      const said = `No answer came to the last request, for a lease until ${dateTime(iso(ENDS + 3 * DAY))}.`;
      expect(again.getByText(/^No answer came/)).toHaveTextContent(
        `${said} Asking again repeats it.`,
      );
      expect(again.getByLabelText('By')).toHaveValue('3');
      type(again, 'By', '4');
      expect(again.getByText(/^No answer came/).textContent).toBe(said);
      type(again, 'By', '3');
      ask(again);
      await waitFor(() => expect(extend).toHaveBeenCalledTimes(2));
      expect(extend.mock.calls[1]).toEqual(extend.mock.calls[0]);
      await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
      expect(reopen().queryByText(/^No answer came/)).not.toBeInTheDocument();
    });

    it('forgets the request once the server is on another node, with a lease of its own', async () => {
      // The page of a Host stays with it through a replacement.
      close(await loseTheAnswer({}, 'runner-a'));
      await endMovesTo(ENDS + 9 * DAY, { id: 'resource-b' });
      const again = reopen();
      expect(again.getByRole('status')).toBeEmptyDOMElement();
      expect(again.queryByText(/^No answer came/)).not.toBeInTheDocument();
      expect(again.getByLabelText('By')).toHaveValue('7');
    });

    it('counts from the same moment again where the lease has no known end', async () => {
      close(await loseTheAnswer({ expires_at: null }));
      vi.setSystemTime(Date.now() + HOUR);
      ask(reopen());
      await waitFor(() => expect(extend).toHaveBeenCalledTimes(2));
      expect(extend.mock.calls[1]).toEqual(extend.mock.calls[0]);
    });

    it('shows the request itself once it is found', async () => {
      const dialog = await loseTheAnswer();
      const { request_id } = extend.mock.calls[0][1];
      operations.mockResolvedValue({
        operations: [
          asked({
            request_id,
            state: 'blocked',
            created_at: iso(NOW - DAY),
            extension: { target_expires_at: iso(ENDS + 3 * DAY), asked_by: null },
          }),
        ],
      });
      close(dialog);
      readAgain();
      await waitFor(() => expect(fact('Last asked')).toHaveTextContent('Stopped'));
      const again = reopen();
      expect(again.queryByText(/^No answer came/)).not.toBeInTheDocument();
      expect(again.getByText('Last asked').nextElementSibling).toHaveTextContent('Stopped');
    });

    const REFUSED = 'The provider refused the extension.';
    const lostOne = () => extend.mock.calls[0][1];

    it.each([
      ['failed', 'The request failed.'],
      ['blocked', 'The request was stopped.'],
    ] as const)('shows that it %s, as its repetition is answered', async (state, words) => {
      close(await loseTheAnswer());
      const again = reopen();
      const { request_id } = lostOne();
      const answered = asked({
        request_id,
        state,
        message: REFUSED,
        blocked_reasons: [
          { code: 'refused', message: REFUSED },
          { code: 'quota', message: 'The project has no hours left.' },
        ],
        created_at: iso(NOW - MINUTE),
      });
      operations.mockResolvedValue({ operations: [answered] });
      extend.mockResolvedValueOnce({ operation: answered });
      ask(again);
      expect(await again.findByRole('alert')).toHaveTextContent(
        `${words} ${REFUSED} The project has no hours left. Asking again makes a new request.`,
      );
      expect(extend.mock.calls[1]).toEqual(extend.mock.calls[0]);
      expect(toast.success).not.toHaveBeenCalled();
      expect(await again.findByText('Last asked')).toBeInTheDocument();
      expect(again.getAllByText(new RegExp(REFUSED))).toHaveLength(1);
      expect(again.getByLabelText('By')).toHaveValue('3');
      const next = held<{ operation: ComputeOperation }>();
      extend.mockReturnValueOnce(next.promise);
      ask(again);
      expect(again.queryByRole('alert')).not.toBeInTheDocument();
      await waitFor(() => expect(extend).toHaveBeenCalledTimes(3));
      await act(async () => next.resolve({ operation: asked() }));
      const third = extend.mock.calls[2][1];
      expect(third).toEqual({ ...lostOne(), request_id: expect.any(String) });
      expect(third.request_id).not.toBe(request_id);
      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledExactlyOnceWith('Asked for 3 more days'),
      );
    });

    it('empties the amount where the end moves after it failed, as it may have been granted', async () => {
      const dialog = await openDialog();
      type(dialog, 'By', '3');
      const answered = asked({ state: 'failed', message: REFUSED });
      extend.mockResolvedValueOnce({ operation: answered });
      ask(dialog);
      await dialog.findByRole('alert');
      expect(dialog.getByLabelText('By')).toHaveValue('3');
      await endMovesTo(ENDS + 3 * DAY);
      await waitFor(() => expect(dialog.getByLabelText('By')).toHaveValue(''));
      ask(dialog);
      expect(extend).toHaveBeenCalledTimes(1);
    });

    it('starts with a new request where the page has read that it failed', async () => {
      close(await loseTheAnswer());
      operations.mockResolvedValue({
        operations: [
          asked({ request_id: lostOne().request_id, state: 'failed', message: REFUSED }),
        ],
      });
      readAgain();
      await waitFor(() => expect(fact('Last asked')).toHaveTextContent('Failed'));
      const again = reopen();
      const last = again.getByText('Last asked').nextElementSibling;
      expect(last).toHaveTextContent('Failed');
      expect(last).toHaveTextContent(REFUSED);
      expect(again.getByLabelText('By')).toHaveValue('3');
      ask(again);
      await waitFor(() => expect(extend).toHaveBeenCalledTimes(2));
      expect(extend.mock.calls[1][1].request_id).not.toBe(lostOne().request_id);
    });

    it('leaves it to the request that was found to say what came of it', async () => {
      close(await loseTheAnswer());
      const { request_id } = lostOne();
      const extension = { target_expires_at: iso(ENDS + 3 * DAY), asked_by: null };
      operations.mockResolvedValue({
        operations: [asked({ request_id, state: 'succeeded', extension })],
      });
      await endMovesTo(ENDS + 3 * DAY);
      await waitFor(() => expect(fact('Last asked')).toHaveTextContent('Done'));
      const again = reopen();
      expect(again.getByText('Last asked').nextElementSibling).toHaveTextContent('Done');
      expect(again.getByRole('status')).toBeEmptyDOMElement();
      expect(again.getByLabelText('By')).toHaveValue('');
    });

    it('says that the lease lasts until then already, as its repetition is answered', async () => {
      close(await loseTheAnswer());
      const again = reopen();
      extend.mockResolvedValueOnce({
        operation: asked({
          request_id: lostOne().request_id,
          state: 'succeeded',
          // Later than what was asked for, so that the provider was asked for nothing.
          result: { actual_expires_at: '2027-01-06T13:00:00+00:00' },
        }),
      });
      ask(again);
      const lasts = dateTime(iso(ENDS + 5 * DAY));
      await waitFor(() =>
        expect(again.getByRole('status').textContent).toBe(
          `The lease already lasts until ${lasts}.`,
        ),
      );
      expect(toast.success).not.toHaveBeenCalled();
      expect(again.getByLabelText('By')).toHaveValue('');
      // More counts from that end, although the page may not have read it yet.
      expect(again.getByText('Ends').nextElementSibling).toHaveTextContent(lasts);
      await endMovesTo(ENDS + 5 * DAY);
      expect(again.getByRole('status')).toHaveTextContent('already lasts');
      type(again, 'By', '1');
      ask(again);
      await waitFor(() => expect(extend).toHaveBeenCalledTimes(3));
      expect(extend.mock.calls[2][1].target_expires_at).toBe(iso(ENDS + 6 * DAY));
      expect(extend.mock.calls[2][1].request_id).not.toBe(lostOne().request_id);
    });

    it('says so of a request that is found while the dialog is open', async () => {
      const dialog = await loseTheAnswer();
      operations.mockResolvedValue({
        operations: [asked({ request_id: lostOne().request_id, state: 'succeeded' })],
      });
      readAgain();
      await waitFor(() => expect(fact('Last asked')).toHaveTextContent('Done'));
      await endMovesTo(ENDS + 3 * DAY);
      expect(dialog.getByRole('status')).toHaveTextContent('changed while this was open');
      expect(dialog.getByLabelText('By')).toHaveValue('');
    });

    it('asks for no amount again while nobody knows what came of it', async () => {
      close(await loseTheAnswer());
      const again = reopen();
      extend.mockResolvedValueOnce({
        operation: asked({ state: 'unknown', message: 'The provider did not answer.' }),
      });
      ask(again);
      expect(await again.findByRole('alert')).toHaveTextContent(
        'It is not known what came of the request. The provider did not answer.',
      );
      expect(again.getByLabelText('By')).toHaveValue('');
      expect(toast.success).not.toHaveBeenCalled();
      type(again, 'By', '3');
      expect(again.queryByRole('alert')).not.toBeInTheDocument();
    });

    it.each([
      ['a refusal', new APIError('unmanaged_scope', 'Nothing renews this lease.', 409), false],
      ['an error of the service', new APIError('SERVER_ERROR', 'HTTP 500: ', 500), true],
      ['an answer that took too long', new APIError('TIMEOUT_ERROR', 'HTTP 408: ', 408), true],
    ])('remembers the request after %s only if it may have arrived', async (_, cause, kept) => {
      extend.mockRejectedValueOnce(cause);
      const dialog = await openDialog();
      ask(dialog);
      await dialog.findByRole('alert');
      close(dialog);
      expect(reopen().queryAllByText(/^No answer came/)).toHaveLength(kept ? 1 : 0);
    });
  });

  describe('when the end changes while it is open', () => {
    const CHANGED = 'The end of the lease changed while this was open';

    it('counts anew, says so, and sends nothing the reader has not seen', async () => {
      const dialog = await openDialog();
      await endMovesTo(ENDS + 2 * DAY);
      expect(dialog.getByText('Ends').nextElementSibling).toHaveTextContent(
        dateTime(iso(ENDS + 2 * DAY)),
      );
      expect(dialog.getByLabelText('By')).toHaveAccessibleDescription(
        `New end ${dateTime(iso(ENDS + 9 * DAY))}`,
      );
      expect(dialog.getByRole('status')).toHaveTextContent(
        `${CHANGED}, and the new end counts from it.`,
      );
      ask(dialog);
      expect(dialog.getByRole('alert')).toHaveTextContent('Nothing was sent');
      expect(extend).not.toHaveBeenCalled();
      ask(dialog);
      await waitFor(() => expect(extend).toHaveBeenCalledOnce());
      expect(extend.mock.calls[0][1].target_expires_at).toBe(iso(ENDS + 9 * DAY));
    });

    it('does not take an edit of the reason for a look at the new end', async () => {
      const dialog = await openDialog();
      await endMovesTo(ENDS + 7 * DAY);
      type(dialog, 'Reason', 'Another course');
      ask(dialog);
      expect(dialog.getByRole('alert')).toHaveTextContent('Nothing was sent');
      expect(extend).not.toHaveBeenCalled();
      type(dialog, 'Reason', 'A third course');
      ask(dialog);
      await waitFor(() => expect(extend).toHaveBeenCalledOnce());
      expect(extend.mock.calls[0][1]).toMatchObject({
        target_expires_at: iso(ENDS + 14 * DAY),
        reason: 'A third course',
      });
    });

    it('takes an edit of the amount after it as seen', async () => {
      const dialog = await openDialog();
      await endMovesTo(ENDS + 2 * DAY);
      type(dialog, 'By', '1');
      ask(dialog);
      await waitFor(() => expect(extend).toHaveBeenCalledOnce());
      expect(extend.mock.calls[0][1].target_expires_at).toBe(iso(ENDS + 3 * DAY));
    });

    it('takes a date chosen after it as seen, and tells of an answer that is lost then', async () => {
      const dialog = await openDialog();
      await chooseUnit(dialog, 'until a date');
      await endMovesTo(ENDS + 2 * DAY);
      type(dialog, 'Until', localMinute(ENDS + 4 * DAY));
      extend.mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'Failed to fetch'));
      ask(dialog);
      await dialog.findByRole('alert');
      expect(extend.mock.calls[0][1].target_expires_at).toBe(iso(ENDS + 4 * DAY));
      type(dialog, 'Reason', 'Another course');
      expect(dialog.getByText(/^No answer came/)).toBeInTheDocument();
    });

    it('keeps a date that was chosen, unless the lease lasts longer by now', async () => {
      const dialog = await openDialog();
      await chooseUnit(dialog, 'until a date');
      type(dialog, 'Until', localMinute(ENDS + 3 * DAY));
      await endMovesTo(ENDS + 2 * DAY);
      expect(dialog.getByRole('status').textContent).toBe(`${CHANGED}.`);
      expect(dialog.getByLabelText('Until')).toHaveValue(localMinute(ENDS + 3 * DAY));
      expect(button(dialog)).toBeEnabled();
      await endMovesTo(ENDS + 4 * DAY);
      expect(dialog.getByLabelText('Until')).toHaveAccessibleDescription(
        'The lease already lasts until then',
      );
      expect(button(dialog)).toBeDisabled();
      expect(extend).not.toHaveBeenCalled();
    });
  });

  describe('until a date', () => {
    it('asks for that date, starting from the end shown so far', async () => {
      const dialog = await openDialog();
      await chooseUnit(dialog, 'until a date');
      expect(dialog.getByLabelText('Until')).toHaveValue(localMinute(ENDS + 7 * DAY));
      type(dialog, 'Until', localMinute(ENDS + 11 * DAY));
      expect(dialog.getByLabelText('Until')).toHaveAccessibleDescription(
        `New end ${dateTime(iso(ENDS + 11 * DAY))}`,
      );
      ask(dialog);
      await waitFor(() => expect(extend).toHaveBeenCalledOnce());
      expect(extend.mock.calls[0][1].target_expires_at).toBe(iso(ENDS + 11 * DAY));
      await waitFor(() =>
        expect(toast.success).toHaveBeenCalledExactlyOnceWith(
          `Asked for a lease until ${dateTime(iso(ENDS + 11 * DAY))}`,
        ),
      );
    });

    it('goes back to an amount in the unit that is chosen', async () => {
      const dialog = await openDialog();
      await chooseUnit(dialog, 'until a date');
      await chooseUnit(dialog, 'hours');
      expect(dialog.getByLabelText('By')).toHaveValue('7');
      expect(dialog.getByLabelText('By')).toHaveAccessibleDescription(
        `New end ${dateTime(iso(ENDS + 7 * HOUR))}`,
      );
    });

    it.each([
      ['no later than the present end', ENDS, 'The lease already lasts until then', ENDS],
      ['in the past', NOW - HOUR, 'This time has passed', null],
      ['past the last year', Date.UTC(9999, 11, 31, 20), 'This is too far ahead', ENDS],
    ])('refuses one %s', async (_, chosen, words, end) => {
      const dialog = await openDialog({ expires_at: end === null ? null : iso(end) });
      await chooseUnit(dialog, 'until a date');
      type(dialog, 'Until', localMinute(chosen));
      expect(dialog.getByLabelText('Until')).toHaveAccessibleDescription(words);
      expect(button(dialog)).toBeDisabled();
      type(dialog, 'Until', '');
      expect(dialog.getByLabelText('Until')).not.toHaveAccessibleDescription();
      expect(button(dialog)).toBeDisabled();
    });
  });

  describe('beside another request', () => {
    const extension = (asked_by: NonNullable<ComputeOperation['extension']>['asked_by']) => ({
      target_expires_at: iso(ENDS + 5 * DAY),
      asked_by,
    });
    const token = {
      actor_id: 'admin-token',
      actor_type: 'break_glass',
      actor_account_id: null,
    } as const;
    const openBeside = async (over: Partial<ComputeOperation>) => {
      operations.mockResolvedValue({ operations: [asked(over)] });
      const dialog = await openDialog();
      return { dialog, last: dialog.queryByText('Last asked')?.nextElementSibling };
    };

    it('shows one under way, however old, and starts with no amount', async () => {
      const { dialog, last } = await openBeside({
        state: 'waiting',
        created_at: iso(NOW - 2 * DAY),
        extension: extension(token),
      });
      expect(last).toHaveTextContent(
        `2d ago by Shared recovery token, until ${dateTime(iso(ENDS + 5 * DAY))} Waiting`,
      );
      expect(dialog.getByLabelText('By')).toHaveValue('');
      // Seven stays seven days for a reader used to the field.
      expect(dialog.getByRole('combobox', { name: 'Unit of the extension' })).toHaveTextContent(
        'days',
      );
    });

    it('shows one that was just granted, and starts with no amount', async () => {
      const { dialog, last } = await openBeside({
        state: 'succeeded',
        created_at: iso(NOW - 9 * MINUTE),
        extension: extension(null),
      });
      expect(last).toHaveTextContent(
        `9m ago, automatically, until ${dateTime(iso(ENDS + 5 * DAY))} Done`,
      );
      expect(dialog.getByLabelText('By')).toHaveValue('');
    });

    it('shows one that was just refused, which adds nothing', async () => {
      const { dialog, last } = await openBeside({
        state: 'blocked',
        message: 'The provider refused it.',
        created_at: iso(NOW - 9 * MINUTE),
      });
      // As an earlier control plane sends it: without the end and who asked.
      expect(last?.textContent).toBe('9m ago StoppedThe provider refused it.');
      expect(dialog.getByLabelText('By')).toHaveValue('7');
    });

    it('leaves out one that was granted before', async () => {
      const { dialog, last } = await openBeside({
        state: 'succeeded',
        created_at: iso(NOW - 11 * MINUTE),
      });
      expect(last).toBeUndefined();
      expect(dialog.getByLabelText('By')).toHaveValue('7');
    });

    it('says that the requests could not be read', async () => {
      operations.mockRejectedValue(new APIError('SERVER_ERROR', 'HTTP 500: ', 500));
      const dialog = await openDialog();
      expect(dialog.getByText('Last asked').nextElementSibling).toHaveTextContent(
        'Could not be read',
      );
    });
  });

  it('counts from the moment of the last edit where the end is not known', async () => {
    const dialog = await openDialog({ expires_at: null });
    vi.setSystemTime(Date.now() + HOUR);
    const edited = Date.now();
    type(dialog, 'Reason', 'A longer course');
    vi.setSystemTime(Date.now() + HOUR);
    ask(dialog);
    await waitFor(() => expect(extend).toHaveBeenCalledOnce());
    expect(extend.mock.calls[0][1].target_expires_at).toBe(iso(edited + 7 * DAY));
  });

  it('says that the provider reads the reason only where it does', async () => {
    const dialog = await openDialog();
    expect(dialog.getByText('shown to the provider')).toBeInTheDocument();
    cleanup();
    const other = await openDialog({ provider_id: 'chameleon' });
    expect(other.queryByText('shown to the provider')).not.toBeInTheDocument();
  });

  it('says from when the provider extends the lease, until then', async () => {
    const dialog = await openDialog({ extendable_from: iso(NOW + DAY) });
    expect(dialog.getByText('Can be extended').nextElementSibling).toHaveTextContent(
      `From ${dateTime(iso(NOW + DAY))}. A request made now waits until then.`,
    );
    expect(button(dialog)).toBeEnabled();
    cleanup();
    const open = await openDialog({ extendable_from: iso(NOW - HOUR) });
    expect(open.queryByText('Can be extended')).not.toBeInTheDocument();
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
