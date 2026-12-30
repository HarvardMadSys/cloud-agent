// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { getCarriedContent } from '@/lib/api/agents';
import { translate, type TranslationKey } from '@/lib/i18n/translate';
import { compositionEntry, promptEntry } from '@/test/threadContext';
import { EntryRow, entryLabel } from './RequestComposition';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getCarriedContent: vi.fn(),
}));

const STEER = 'Also add a --json flag, and keep the output sorted by count.';

const ENTRY = compositionEntry({
  category: 'user',
  name: null,
  span_id: '2:4',
  side: 'input',
  turn_no: 2,
  chars: STEER.length,
  preview: STEER,
});
const TEXT = { spanId: '2:4', side: 'input' };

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
  vi.mocked(getCarriedContent).mockReset();
});

it('names a prompt by its run, and says the category of a text without a name once', () => {
  const t = (key: TranslationKey, vars?: Record<string, string | number>) =>
    translate('en', key, vars);
  expect(entryLabel(promptEntry({ turn_no: 2 }), t)).toBe('Run 2 prompt');
  expect(entryLabel(compositionEntry({ name: 'Bash' }), t)).toBe('Bash');
  render(row('j2'));
  expect(screen.getByTitle('User messages')).toHaveTextContent('User messages · run 2');
});

describe('EntryRow', () => {
  it('shows an item’s stored text once when the page refreshes with another run as its job', async () => {
    vi.mocked(getCarriedContent).mockImplementation(async (_job, _text, offset = 0) => ({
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
    await vi.waitFor(() => expect(getCarriedContent).toHaveBeenCalledWith('j3', TEXT, 0));
    expect(await screen.findByText(STEER, { selector: 'pre' })).toBeInTheDocument();
    expect(screen.getByText(count)).toBeInTheDocument();
    expect(screen.queryByText(`${STEER.length * 2} of`, { exact: false })).not.toBeInTheDocument();
  });

  it('says that it reads an item again, once all of it is shown', async () => {
    const all = {
      offset: 0,
      text: STEER,
      total_chars: STEER.length,
      truncated: false,
      next_offset: null,
    };
    let answer = (_: typeof all) => {};
    vi.mocked(getCarriedContent)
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
      offset,
      text,
      total_chars: 6,
      truncated: false,
      next_offset: next,
    });
    vi.mocked(getCarriedContent)
      .mockResolvedValueOnce(window(0, 'abc', 3))
      .mockResolvedValueOnce(window(4, 'ef', null))
      .mockResolvedValueOnce(window(3, 'def', null));
    render(row('j2'));
    fireEvent.click(screen.getByRole('button', { name: 'Show content' }));
    expect(await screen.findByText('3 of 6 characters')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    expect(await screen.findByText(/did not continue where the text above ends/)).toBeVisible();
    expect(screen.getByText('abc', { selector: 'pre' })).toBeInTheDocument();
    expect(getCarriedContent).toHaveBeenLastCalledWith('j2', TEXT, 3);

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    expect(await screen.findByText('abcdef', { selector: 'pre' })).toBeInTheDocument();
    expect(screen.getByText('6 of 6 characters')).toBeInTheDocument();
    expect(screen.queryByText(/did not continue/)).not.toBeInTheDocument();
  });
});
