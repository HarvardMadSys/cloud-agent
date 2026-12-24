// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getEventContent, type CompositionEntryApi } from '@/lib/api/agents';
import { EntryRow } from './RequestComposition';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getEventContent: vi.fn(),
}));

const STEER = 'Also add a --json flag, and keep the output sorted by count.';

const ENTRY: CompositionEntryApi = {
  category: 'user_messages',
  label: 'steer',
  event_id: 41,
  job_id: 'j2',
  turn_no: 2,
  chars: STEER.length,
  tokens: 15,
  truncated: false,
  preview: STEER,
};

function row(jobId: string) {
  return (
    <LocaleProvider>
      <ul>
        <EntryRow entry={ENTRY} jobId={jobId} onOpenPoint={vi.fn()} onOpenTurn={vi.fn()} />
      </ul>
    </LocaleProvider>
  );
}

afterEach(() => {
  cleanup();
  vi.mocked(getEventContent).mockReset();
});

describe('EntryRow', () => {
  it('shows an item’s stored text once when the page refreshes with another run as its job', async () => {
    vi.mocked(getEventContent).mockImplementation(async (_job, eventId, offset = 0) => ({
      event_id: eventId,
      event_type: 'user_message',
      phase: null,
      offset,
      text: STEER,
      total_chars: STEER.length,
      truncated: false,
      next_offset: null,
    }));
    const view = render(row('j2'));
    fireEvent.click(screen.getByRole('button', { name: 'Show content' }));
    const count = `${STEER.length} of ${STEER.length} characters`;
    expect(await screen.findByText(count)).toBeInTheDocument();

    // A live refresh: the newest run is now the page's job, and the item is read again.
    view.rerender(row('j3'));
    await vi.waitFor(() => expect(getEventContent).toHaveBeenCalledWith('j3', 41, 0));
    expect(await screen.findByText(STEER, { selector: 'pre' })).toBeInTheDocument();
    expect(screen.getByText(count)).toBeInTheDocument();
    expect(screen.queryByText(`${STEER.length * 2} of`, { exact: false })).not.toBeInTheDocument();
  });

  it('says that it reads an item again, once all of it is shown', async () => {
    const all = {
      event_id: 41,
      event_type: 'user_message',
      phase: null,
      offset: 0,
      text: STEER,
      total_chars: STEER.length,
      truncated: false,
      next_offset: null,
    };
    let answer = (_: typeof all) => {};
    vi.mocked(getEventContent)
      .mockResolvedValueOnce(all)
      .mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    const view = render(row('j2'));
    fireEvent.click(screen.getByRole('button', { name: 'Show content' }));
    expect(await screen.findByText(STEER, { selector: 'pre' })).toBeInTheDocument();
    expect(screen.queryByText('Loading…')).not.toBeInTheDocument();

    view.rerender(row('j3'));
    expect(await screen.findByText('Loading…')).toBeInTheDocument();
    expect(screen.getByText(STEER, { selector: 'pre' })).toBeInTheDocument();
    answer(all);
    await waitFor(() => expect(screen.queryByText('Loading…')).not.toBeInTheDocument());
  });

  it('says so when a later window does not continue the text, and joins the next one that does', async () => {
    const window = (offset: number, text: string, next: number | null) => ({
      event_id: 41,
      event_type: 'user_message',
      phase: null,
      offset,
      text,
      total_chars: 6,
      truncated: false,
      next_offset: next,
    });
    vi.mocked(getEventContent)
      .mockResolvedValueOnce(window(0, 'abc', 3))
      .mockResolvedValueOnce(window(4, 'ef', null))
      .mockResolvedValueOnce(window(3, 'def', null));
    render(row('j2'));
    fireEvent.click(screen.getByRole('button', { name: 'Show content' }));
    expect(await screen.findByText('3 of 6 characters')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    expect(await screen.findByText(/did not continue where the text above ends/)).toBeVisible();
    expect(screen.getByText('abc', { selector: 'pre' })).toBeInTheDocument();
    expect(getEventContent).toHaveBeenLastCalledWith('j2', 41, 3);

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    expect(await screen.findByText('abcdef', { selector: 'pre' })).toBeInTheDocument();
    expect(screen.getByText('6 of 6 characters')).toBeInTheDocument();
    expect(screen.queryByText(/did not continue/)).not.toBeInTheDocument();
  });
});
