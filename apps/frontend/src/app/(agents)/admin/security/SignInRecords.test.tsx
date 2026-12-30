// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { countLoginEvents, purgeLoginEvents } from '@/lib/api/accountAdmin';
import { APIError } from '@/lib/utils/errors';
import { deferred } from '@/test/deferred';
import { expectReady } from '@/test/heldRequest';
import { inTimeZone } from '@/test/timeZone';

import { SignInRecords } from './SignInRecords';

vi.mock('@/lib/api/accountAdmin', () => ({ countLoginEvents: vi.fn(), purgeLoginEvents: vi.fn() }));

const counts = vi.mocked(countLoginEvents);
const purge = vi.mocked(purgeLoginEvents);
const said = vi.spyOn(toast, 'success').mockReturnValue('');

const days = () => screen.getByRole('textbox', { name: 'Delete records older than' });
const ask = (value?: string) => {
  if (value !== undefined) fireEvent.change(days(), { target: { value } });
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
};
const phrase = () => screen.getByRole('textbox', { name: 'Type delete records to confirm' });
const confirm = (name: string) => {
  fireEvent.change(phrase(), { target: { value: 'delete records' } });
  fireEvent.click(screen.getByRole('button', { name }));
};
const answers = (count: number, oldest: string | null) =>
  counts.mockImplementation(async (before) => ({ before, count, oldest_at: oldest }));

describe('Admin → Security → Sign-in records, in New York', () => {
  inTimeZone('America/New_York');

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'], now: Date.parse('2026-12-29T17:30:00Z') });
    counts.mockReset();
    purge.mockReset();
    said.mockClear();
    answers(1204, '2025-02-03T09:00:00Z');
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('names the number and the day, and deletes by that day however late the answer is', async () => {
    purge.mockResolvedValue({ deleted: 1204 });
    render(<SignInRecords />);
    ask();
    const question = await screen.findByRole('dialog', { name: 'Delete old sign-in records?' });
    // The start of 30 September in New York, 90 days before the 29th of December.
    const moment = '2026-09-30T04:00:00.000Z';
    expect(counts).toHaveBeenCalledExactlyOnceWith(moment);
    expect(question).toHaveAccessibleDescription(
      'This deletes every sign-in record from before 30 Sep 2026: 1,204 records, the oldest from 3 Feb 2025. This cannot be undone.',
    );

    // The question is left open past midnight.
    vi.setSystemTime(Date.parse('2026-12-31T09:00:00Z'));
    confirm('Delete 1,204 records');
    await waitFor(() => expect(question).not.toBeInTheDocument());
    expect(purge).toHaveBeenCalledExactlyOnceWith({ before: moment });
    expect(counts).toHaveBeenCalledOnce();
    expect(said).toHaveBeenCalledExactlyOnceWith('1,204 sign-in records deleted');
  });

  it('waits for the exact words before it deletes anything', async () => {
    render(<SignInRecords />);
    ask('30');
    const question = await screen.findByRole('dialog');
    const remove = within(question).getByRole('button', { name: 'Delete 1,204 records' });
    expect(phrase()).toHaveFocus();
    expect(remove).toHaveClass('ui-button-danger');
    expect(remove).toBeDisabled();
    fireEvent.change(phrase(), { target: { value: 'delete record' } });
    expect(remove).toBeDisabled();
    fireEvent.submit(phrase());
    fireEvent.change(phrase(), { target: { value: 'delete records' } });
    expectReady(remove);
    fireEvent.click(within(question).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(purge).not.toHaveBeenCalled();
    expect(days()).toHaveValue('30');
  });

  it('speaks of one record in the singular', async () => {
    answers(1, '2026-12-27T09:00:00Z');
    purge.mockResolvedValue({ deleted: 1 });
    render(<SignInRecords />);
    ask('1');
    expect(await screen.findByRole('dialog')).toHaveAccessibleDescription(
      'This deletes every sign-in record from before 28 Dec 2026: 1 record, from 27 Dec 2026. This cannot be undone.',
    );
    confirm('Delete 1 record');
    await waitFor(() => expect(said).toHaveBeenCalledWith('1 sign-in record deleted'));
  });

  it('says why there is nothing to ask', async () => {
    answers(0, '2026-11-03T15:00:00Z');
    render(<SignInRecords />);
    ask();
    expect(
      await screen.findByText(
        'No sign-in record is from before 30 Sep 2026. The oldest is from 3 Nov 2026.',
      ),
    ).toHaveRole('status');
    expect(days()).toHaveAccessibleDescription(/^days No sign-in record/);

    fireEvent.change(days(), { target: { value: '60' } });
    expect(screen.queryByText(/No sign-in record/)).not.toBeInTheDocument();
    answers(0, null);
    ask();
    expect(await screen.findByText('There are no sign-in records.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it.each(['', '0', '-3', '1.5', '36501', 'ninety', '1,5'])(
    'asks nothing for "%s" days',
    async (value) => {
      render(<SignInRecords />);
      ask(value);
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'Enter a whole number from 1 to 36,500.',
      );
      expect(days()).toBeInvalid();
      expect(counts).not.toHaveBeenCalled();
      ask('36,500');
      await waitFor(() => expect(counts).toHaveBeenCalledOnce());
      expect(days()).toBeValid();
    },
  );

  it('keeps the question and what was typed when the deletion is refused', async () => {
    purge.mockRejectedValueOnce(new APIError('UNKNOWN_ERROR', 'The control plane is busy.', 503));
    purge.mockResolvedValueOnce({ deleted: 0 });
    render(<SignInRecords />);
    ask();
    await screen.findByRole('dialog');
    confirm('Delete 1,204 records');
    expect(await screen.findByRole('alert')).toHaveTextContent('The control plane is busy.');
    expect(phrase()).toHaveValue('delete records');
    expect(said).not.toHaveBeenCalled();

    // The one that failed for the page may have gone through, and another administrator's too.
    fireEvent.click(screen.getByRole('button', { name: 'Delete 1,204 records' }));
    await waitFor(() =>
      expect(said).toHaveBeenCalledWith('These sign-in records were deleted already'),
    );
  });

  it('is held while the deletion is on its way', async () => {
    const sent = deferred<{ deleted: number }>();
    purge.mockReturnValue(sent.promise);
    render(<SignInRecords />);
    ask();
    const question = await screen.findByRole('dialog');
    confirm('Delete 1,204 records');
    confirm('Delete 1,204 records');
    fireEvent.keyDown(document, { key: 'Escape' });
    fireEvent.click(within(question).getByRole('button', { name: 'Cancel' }));
    expect(question).toBeInTheDocument();
    expect(purge).toHaveBeenCalledOnce();
    sent.resolve({ deleted: 1204 });
    await waitFor(() => expect(question).not.toBeInTheDocument());
  });

  it('says why the records were not counted, and asks nothing', async () => {
    counts.mockRejectedValueOnce(new APIError('NETWORK_ERROR', 'No connection.'));
    counts.mockRejectedValueOnce(new APIError('NOT_FOUND', 'Account not found.', 404));
    render(<SignInRecords />);
    ask();
    expect(await screen.findByRole('alert')).toHaveTextContent('Network error.');
    // The control plane from before the update takes the address for that of an account.
    ask();
    expect(
      await screen.findByText(
        'Records can be deleted here once the update of the control plane is finished.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});
