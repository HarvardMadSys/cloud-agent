// @vitest-environment jsdom
// File Activity as a reader uses it: the filters show the server's counts, a
// row expands into its recorded operations with their turn and source step,
// and the section says which bounded window its totals describe.

import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getAgentFileActivity,
  getAgentFileOperations,
  type FileActivityApi,
  type FileOperationsPageApi,
} from '@/lib/api/agents';

import { FileActivity } from './FileActivity';
import { fileOperation, fileRow, filesPage, operationsPage } from '@/test/contextCalls';
import { deferred } from '@/test/deferred';
import { expectReady } from '@/test/heldRequest';
import { loadDictionary } from '@/lib/i18n/translate';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentFileActivity: vi.fn(),
  getAgentFileOperations: vi.fn(),
}));

const mockedActivity = vi.mocked(getAgentFileActivity);
const mockedOperations = vi.mocked(getAgentFileOperations);

const APP = fileRow({ reads: 2, added: 12, removed: 5, operations: 3 });
const NOTES = fileRow({
  path: '/workspace/docs/notes 深い.md',
  type_label: 'MD',
  file_kind: 'markup',
  added: 2,
  removed_unknown_ops: 1,
});
const VIEW = filesPage([APP, NOTES], { totals: { added: 14, removed: 5, unattributed: 1 } });
const WRITTEN = fileOperation({ span_id: '2:10', added: 12, removed: null });
const UNANSWERED = fileOperation({
  span_id: '2:3',
  at: null,
  tool: 'Read',
  kind: 'read',
  status: 'not_recorded',
  added: null,
  removed: null,
});

const PAGE = operationsPage([WRITTEN, UNANSWERED]);

function renderSection(onOpenPoint = vi.fn(), onOpenTurn = vi.fn()) {
  render(
    <LocaleProvider>
      <FileActivity
        jobId="job-2"
        onOpenPoint={onOpenPoint}
        onOpenTurn={onOpenTurn}
        revision=""
        active={false}
      />
    </LocaleProvider>,
  );
  return { onOpenPoint, onOpenTurn };
}

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  mockedActivity.mockResolvedValue(VIEW);
  mockedOperations.mockResolvedValue(PAGE);
});

afterEach(cleanup);

describe('FileActivity', () => {
  it('says that the list is incomplete when a change could not be recorded in full', async () => {
    mockedActivity.mockResolvedValue(
      filesPage([APP], { totals: { files: 549, incomplete_changes: 1 } }),
    );
    renderSection();
    expect(await screen.findByText('549 files')).toBeInTheDocument();
    expect(screen.getByText('some files not listed')).toBeInTheDocument();
  });

  it('draws the recorded files with their counts, churn, paths and bounded window', async () => {
    renderSection();
    const name = await screen.findByText('app.ts');
    expect(name).toBeInTheDocument();
    const long = screen.getByText('notes 深い.md');
    expect(long).toBeInTheDocument();
    expect(screen.getByText('TS')).toBeInTheDocument();
    expect(screen.getByText('MD')).toBeInTheDocument();
    // One known and one unknown removed side: a dash, never 0. The headline
    // total repeats the known figure, so the row's own pair is located first.
    expect(screen.getAllByText('−5').length).toBeGreaterThan(0);
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
    expect(screen.queryByText('+0')).not.toBeInTheDocument();
    expect(mockedActivity).toHaveBeenCalledWith(
      'job-2',
      expect.objectContaining({ sort: 'active', filter: 'all', limit: 25 }),
      expect.anything(),
    );

    expect(screen.getByText('File calls read: 40')).toBeInTheDocument();
    const detail = screen.getByTitle(
      /File calls read: 40\. Runs: 2\. Attempts: 2\. Net Git diff is not read here\./,
    );
    expect(detail).toBeInTheDocument();
    expect(screen.queryByText(/Net Git diff is not read here/)).not.toBeInTheDocument();

    expect(name.className).toContain('truncate');
    expect(name.className).toContain('max-w-full');
    expect(name.className).toContain('shrink-0');
    const row = name.closest('button');
    expect(row).toHaveAttribute('title', '/workspace/src/app.ts');
    expect(row).toHaveAttribute('aria-label', 'Show operations on app.ts');
    expect(long.closest('button')?.textContent).toContain('/workspace/docs/');
    expect(long.className).toContain('font-medium');
  });

  it('asks the server for the chosen filter and sort', async () => {
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByRole('button', { name: /^Written/ }));
    await waitFor(() =>
      expect(mockedActivity).toHaveBeenCalledWith(
        'job-2',
        expect.objectContaining({ filter: 'written' }),
        expect.anything(),
      ),
    );
  });

  it('expands a row into its recorded operations with source navigation', async () => {
    const { onOpenPoint, onOpenTurn } = renderSection();
    await screen.findByText('app.ts');
    const toggle = screen.getByLabelText('Show operations on app.ts');
    toggle.focus();
    expect(toggle).toHaveFocus();
    fireEvent.click(toggle);
    expect(await screen.findByText(/of 2 recorded operations shown/)).toBeInTheDocument();
    expect(
      screen.getByRole('list', { name: 'Recorded operations on /workspace/src/app.ts' }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Hide operations on app.ts')).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    expect(screen.getAllByText('Write').length).toBeGreaterThan(0);
    // An unanswered call is listed as having no recorded result, never as a write.
    expect(screen.getByText(/no result recorded/)).toBeInTheDocument();
    const steps = screen.getAllByRole('button', { name: 'Step' });
    fireEvent.click(steps[0]);
    expect(onOpenPoint).toHaveBeenCalledWith({ jobId: 'j2', turnNo: 2, spanId: '2:10' });
    fireEvent.click(screen.getAllByRole('button', { name: 'Run' })[0]);
    expect(onOpenTurn).toHaveBeenCalledWith('j2', 2);
  });

  it('says that a file has no recorded operations when the read finds none', async () => {
    mockedOperations.mockResolvedValue(null);
    renderSection();
    fireEvent.click(await screen.findByLabelText('Show operations on app.ts'));
    expect(screen.getByText('Loading…')).toBeInTheDocument();
    expect(await screen.findByText('No recorded operation for this file.')).toBeInTheDocument();
    expect(screen.queryByText('Loading…')).not.toBeInTheDocument();
  });

  it('discloses a capped scan instead of calling it the whole history', async () => {
    mockedActivity.mockResolvedValue(
      filesPage([APP], { coverage: { turns: 2, attempts: 2, calls: 20_000, capped: true } }),
    );
    renderSection();
    await screen.findByText('app.ts');
    expect(screen.getByText('newest part of a long history')).toBeInTheDocument();
  });

  it('explains an empty conversation without inventing files', async () => {
    mockedActivity.mockResolvedValue(filesPage([]));
    renderSection();
    expect(
      await screen.findByText('No recorded file operations in this task yet.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('app.ts')).not.toBeInTheDocument();
  });

  it('distinguishes no match from an empty conversation', async () => {
    mockedActivity.mockResolvedValueOnce(VIEW);
    mockedActivity.mockResolvedValue(filesPage([]));
    renderSection();
    await screen.findByText('app.ts');
    const input = screen.getByPlaceholderText('Filter by path…');
    fireEvent.change(input, { target: { value: 'zzz' } });
    expect(await screen.findByText('No file matches this search and filter.')).toBeInTheDocument();
    expect(mockedActivity).toHaveBeenCalledWith(
      'job-2',
      expect.objectContaining({ q: 'zzz' }),
      expect.anything(),
    );
  });

  it('draws the Chinese strings under the Chinese locale', async () => {
    await loadDictionary('zh-CN');
    window.localStorage.setItem('agents.locale', 'zh-CN');
    renderSection();
    expect(await screen.findByText('文件活动')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^写入/ })).toBeInTheDocument();
  });

  it('marks a delegated operation rather than folding it into the conversation', async () => {
    mockedOperations.mockResolvedValue(operationsPage([fileOperation({ subagent: true })]));
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    const detail = await screen.findByTitle(/by a delegated agent/);
    expect(detail).toBeInTheDocument();
    expect(screen.queryByText(/by a delegated agent/)).not.toBeInTheDocument();
  });

  // A superseded operation is marked with ↻ and says why in its title; fading it would take its
  // words under AA contrast.
  it('marks a superseded operation without fading it', async () => {
    mockedOperations.mockResolvedValue(operationsPage([fileOperation({ superseded: true })]));
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    const detail = await screen.findByTitle(/from an attempt a retry replaced/);
    expect(detail).toHaveTextContent('↻');
    expect(detail.closest('li')).not.toHaveClass('opacity-70');
  });

  it('shows a skipped or cancelled edit in grey and a failed one in the warning amber', async () => {
    const statuses = ['skipped', 'cancelled', 'failed'] as const;
    mockedOperations.mockResolvedValue(
      operationsPage(
        statuses.map((status, no) => fileOperation({ span_id: `2:${no}`, status, added: null })),
      ),
    );
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    const skipped = await screen.findByText(/· skipped/);
    expect(skipped.className).not.toMatch(/amber|warning/);
    expect(screen.getByText(/· cancelled/).className).not.toMatch(/amber|warning/);
    expect(screen.getByText(/· failed/)).toHaveClass('text-status-warning');
  });

  it('groups one multi-file patch by its section inside the file', async () => {
    mockedOperations.mockResolvedValue(
      operationsPage([fileOperation({ patch_index: 2, patch_files: 3 })]),
    );
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    expect(await screen.findByTitle(/part 2 of 3 in one patch/)).toBeInTheDocument();
    const ops = within(
      screen.getByRole('list', { name: 'Recorded operations on /workspace/src/app.ts' }),
    ).getAllByRole('listitem');
    expect(ops).toHaveLength(1);
  });
});

describe('pagination and refresh', () => {
  function threePages() {
    return [0, 1, 2].map((no) =>
      operationsPage([fileOperation({ span_id: `2:${no}` })], {
        total: 3,
        next_cursor: no < 2 ? `cursor-${no}` : null,
      }),
    );
  }

  it('reaches a third page without repeating or losing an operation', async () => {
    const [first, second, third] = threePages();
    mockedOperations.mockResolvedValueOnce(first);
    mockedOperations.mockResolvedValueOnce(second);
    mockedOperations.mockResolvedValueOnce(third);
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    await screen.findByText(/of 3 recorded operations shown/);
    fireEvent.click(screen.getByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(2));
    fireEvent.click(await screen.findByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(3));
    expect(mockedOperations.mock.calls[2][2]).toMatchObject({ cursor: 'cursor-1' });
    const items = within(
      screen.getByRole('list', { name: 'Recorded operations on /workspace/src/app.ts' }),
    ).getAllByRole('listitem');
    expect(items).toHaveLength(3);
  });

  it('offers a retry when a later operations page fails', async () => {
    const [first, second] = threePages();
    mockedOperations.mockResolvedValueOnce(first);
    mockedOperations.mockRejectedValueOnce(new Error('offline'));
    mockedOperations.mockResolvedValueOnce(second);
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    fireEvent.click(await screen.findByRole('button', { name: 'Show earlier operations' }));
    expect(await screen.findByText('The rest of the list could not be read.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(3));
  });

  it('drops a file page that resolves after the search changed', async () => {
    // The first read (the empty search) is held until the new search's read has been drawn.
    const stale = deferred<FileActivityApi | null>();
    mockedActivity.mockReturnValueOnce(stale.promise);
    mockedActivity.mockResolvedValueOnce(filesPage([fileRow({ path: '/workspace/src/fresh.ts' })]));
    renderSection();
    fireEvent.change(screen.getByPlaceholderText('Filter by path…'), {
      target: { value: 'fresh' },
    });
    expect(await screen.findByText('fresh.ts')).toBeInTheDocument();
    expect(mockedActivity).toHaveBeenCalledTimes(2);
    expect(mockedActivity.mock.calls[1][1]).toMatchObject({ q: 'fresh' });

    await act(async () => stale.resolve(VIEW));
    expect(screen.queryByText('app.ts')).not.toBeInTheDocument();
    expect(screen.queryByText('notes 深い.md')).not.toBeInTheDocument();
    expect(screen.getByText('fresh.ts')).toBeInTheDocument();
  });

  it('re-reads when the conversation view asks it to refresh', async () => {
    mockedActivity.mockReset();
    mockedActivity.mockResolvedValue(VIEW);
    const { rerender } = render(
      <LocaleProvider>
        <FileActivity
          jobId="job-2"
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
          revision="1"
          active={false}
        />
      </LocaleProvider>,
    );
    await screen.findByText('app.ts');
    const before = mockedActivity.mock.calls.length;
    rerender(
      <LocaleProvider>
        <FileActivity
          jobId="job-2"
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
          revision="2"
          active={false}
        />
      </LocaleProvider>,
    );
    await waitFor(() => expect(mockedActivity.mock.calls.length).toBeGreaterThan(before));
  });

  it('keeps its rows beside a failed refresh, with a retry', async () => {
    const section = (revision: string) => (
      <LocaleProvider>
        <FileActivity
          jobId="job-2"
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
          revision={revision}
          active={false}
        />
      </LocaleProvider>
    );
    const { rerender } = render(section('1'));
    fireEvent.click(await screen.findByLabelText('Show operations on app.ts'));
    await screen.findByText(/recorded operations shown/);
    mockedActivity.mockRejectedValueOnce(new Error('offline'));
    mockedOperations.mockRejectedValueOnce(new Error('offline'));
    rerender(section('2'));
    const failed = 'File activity could not be read.';
    // The list's own line, and the open file's.
    await waitFor(() => expect(screen.getAllByText(failed)).toHaveLength(2));
    expect(screen.getByText('app.ts')).toBeInTheDocument();
    expect(screen.getByText(/recorded operations shown/)).toBeInTheDocument();

    for (const retry of screen.getAllByRole('button', { name: 'Retry' })) fireEvent.click(retry);
    await waitFor(() => expect(screen.queryByText(failed)).not.toBeInTheDocument());
    expect(screen.getByText('app.ts')).toBeInTheDocument();
  });

  it('reads again every page shown when it refreshes, keeping them until all are read', async () => {
    const file = (name: string, next_cursor: string | null) =>
      filesPage([fileRow({ path: `/workspace/src/${name}` })], { next_cursor });
    const section = (revision: string) => (
      <LocaleProvider>
        <FileActivity
          jobId="job-2"
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
          revision={revision}
          active={false}
        />
      </LocaleProvider>
    );
    let releaseLast: (value: FileActivityApi) => void = () => {};
    mockedActivity
      .mockResolvedValueOnce(file('one.ts', 'old'))
      .mockResolvedValueOnce(file('two.ts', null))
      .mockResolvedValueOnce(file('new.ts', 'new'))
      .mockReturnValueOnce(new Promise((resolve) => (releaseLast = resolve)));
    const { rerender } = render(section('1'));
    fireEvent.click(await screen.findByRole('button', { name: 'Show more files' }));
    await screen.findByText('two.ts');

    rerender(section('2'));
    await waitFor(() => expect(mockedActivity).toHaveBeenCalledTimes(4));
    expect(mockedActivity.mock.calls[3][1]).toMatchObject({ cursor: 'new' });
    expect(screen.getByText('one.ts')).toBeInTheDocument();
    expect(screen.getByText('two.ts')).toBeInTheDocument();
    expect(screen.queryByText('new.ts')).not.toBeInTheDocument();
    releaseLast(file('one.ts', null));
    expect(await screen.findByText('new.ts')).toBeInTheDocument();
    expect(screen.getByText('one.ts')).toBeInTheDocument();
    expect(screen.queryByText('two.ts')).not.toBeInTheDocument();
  });

  it('offers a retry when the first page fails', async () => {
    mockedActivity.mockRejectedValueOnce(new Error('offline'));
    mockedActivity.mockResolvedValueOnce(VIEW);
    renderSection();
    expect(await screen.findByText('File activity could not be read.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('app.ts')).toBeInTheDocument();
  });
});

describe('fencing across queries and settlement', () => {
  it('drops a delayed page 2 of query A that resolves after query B started', async () => {
    const delayed = deferred<FileOperationsPageApi | null>();
    mockedOperations.mockResolvedValueOnce(operationsPage([WRITTEN], { next_cursor: 'a-2' }));
    mockedOperations.mockReturnValueOnce(delayed.promise);
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    await screen.findByText(/recorded operations shown/);
    fireEvent.click(screen.getByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(2));

    mockedActivity.mockResolvedValue(filesPage([]));
    fireEvent.change(screen.getByPlaceholderText('Filter by path…'), {
      target: { value: 'zzz' },
    });
    await waitFor(() =>
      expect(mockedActivity).toHaveBeenCalledWith(
        'job-2',
        expect.objectContaining({ q: 'zzz' }),
        expect.anything(),
      ),
    );
    // The old page 2 now resolves: it must not appear under the new list.
    delayed.resolve(PAGE);
    await waitFor(() =>
      expect(screen.queryByText(/of 2 recorded operations/)).not.toBeInTheDocument(),
    );
  });

  it('follows a settlement that keeps the same turn count', async () => {
    mockedOperations.mockResolvedValueOnce(operationsPage([UNANSWERED]));
    mockedOperations.mockResolvedValueOnce(
      operationsPage([{ ...UNANSWERED, status: 'succeeded' }]),
    );
    const { rerender } = render(
      <LocaleProvider>
        <FileActivity
          jobId="job-2"
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
          revision="1"
          active
        />
      </LocaleProvider>,
    );
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    expect(await screen.findByText(/no result recorded/)).toBeInTheDocument();
    // The turn count is unchanged; only the revision (settlement) moved.
    rerender(
      <LocaleProvider>
        <FileActivity
          jobId="job-2"
          onOpenPoint={vi.fn()}
          onOpenTurn={vi.fn()}
          revision="2"
          active={false}
        />
      </LocaleProvider>,
    );
    await waitFor(() => expect(screen.queryByText(/no result recorded/)).not.toBeInTheDocument());
    expect(mockedOperations).toHaveBeenCalledTimes(2);
  });
});

describe('Operations ownership and terminal settlement', () => {
  it('keeps page 2 usable when a revision arrives while it is loading', async () => {
    const delayed = deferred<FileOperationsPageApi | null>();
    const [first, second, third] = [1, 2, 3].map((no) =>
      operationsPage([fileOperation({ span_id: `2:${no}` })]),
    );
    mockedOperations.mockResolvedValueOnce({ ...first, next_cursor: 'p2' });
    mockedOperations.mockReturnValueOnce(delayed.promise);
    const onOpenPoint = vi.fn();
    const onOpenTurn = vi.fn();
    const { rerender } = render(
      <LocaleProvider>
        <FileActivity
          jobId="job-2"
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
          revision="1"
          active={false}
        />
      </LocaleProvider>,
    );
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    await screen.findByText(/recorded operations shown/);
    fireEvent.click(screen.getByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(2));

    mockedOperations.mockResolvedValueOnce({ ...first, next_cursor: 'p2' });
    rerender(
      <LocaleProvider>
        <FileActivity
          jobId="job-2"
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
          revision="2"
          active={false}
        />
      </LocaleProvider>,
    );
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(3));
    // The stale page resolves now: it must not append, and loading must clear.
    delayed.resolve(second);
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'Show earlier operations' })),
    );
    mockedOperations.mockResolvedValueOnce(third);
    fireEvent.click(screen.getByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(4));
  });

  it('cancels an in-flight page when the row collapses', async () => {
    const delayed = deferred<FileOperationsPageApi | null>();
    mockedOperations.mockResolvedValueOnce({ ...PAGE, next_cursor: 'p2' });
    mockedOperations.mockReturnValueOnce(delayed.promise);
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    fireEvent.click(await screen.findByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(2));
    const signal = mockedOperations.mock.calls[1][3];
    expect(signal).toBeInstanceOf(AbortSignal);
    fireEvent.click(screen.getByLabelText('Hide operations on app.ts'));
    await waitFor(() => expect(signal?.aborted).toBe(true));
    delayed.resolve(PAGE);
  });
});

describe('compact bounded panel', () => {
  function manyFiles(count: number) {
    const names = Array.from({ length: count }, (_, no) => String(no).padStart(2, '0'));
    return filesPage(
      names.map((name) => fileRow({ path: `/workspace/src/module_${name}.ts` })),
      { next_cursor: 'next-page' },
    );
  }

  it('keeps the list in one bounded scroll area with every row inside it', async () => {
    mockedActivity.mockResolvedValue(manyFiles(40));
    renderSection();
    await screen.findByText('module_00.ts');
    const list = screen.getByRole('list', { name: 'File activity' });
    expect(list.className).toContain('overflow-y-auto');
    expect(list.className).toContain('max-h-80');
    const rows = within(list).getAllByRole('listitem');
    expect(rows.length).toBeGreaterThanOrEqual(40);
    for (const row of rows) expect(list.contains(row)).toBe(true);
  });

  it('loads a later page from inside the same scroller', async () => {
    mockedActivity.mockResolvedValue(manyFiles(2));
    mockedActivity
      .mockResolvedValueOnce(manyFiles(2))
      .mockResolvedValueOnce(filesPage([fileRow({ path: '/workspace/src/later.ts' })]));
    renderSection();
    await screen.findByText('module_00.ts');
    fireEvent.click(screen.getByRole('button', { name: 'Show more files' }));
    expect(await screen.findByText('later.ts')).toBeInTheDocument();
    expect(
      screen.getByRole('list', { name: 'File activity' }).contains(screen.getByText('later.ts')),
    ).toBe(true);
  });

  it('offers the sort as pressed buttons, not a native select', async () => {
    renderSection();
    await screen.findByText('app.ts');
    const active = screen.getByRole('button', { name: 'Most active' });
    expect(active).toHaveAttribute('aria-pressed', 'true');
    const byLines = screen.getByRole('button', { name: 'By lines' });
    fireEvent.click(byLines);
    await waitFor(() =>
      expect(mockedActivity).toHaveBeenLastCalledWith(
        'job-2',
        expect.objectContaining({ sort: 'lines' }),
        expect.anything(),
      ),
    );
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
  });
});

describe('a failed later page stays retryable', () => {
  it('re-enables loading after page 2 fails, then loads it', async () => {
    mockedActivity
      .mockResolvedValueOnce(filesPage([APP], { next_cursor: 'page-2' }))
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(filesPage([fileRow({ path: '/workspace/src/recovered.ts' })]));
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByRole('button', { name: 'Show more files' }));

    const retry = await screen.findByRole('button', { name: 'Retry' });
    expectReady(retry);
    expect(screen.getByText('The rest of the list could not be read.')).toBeInTheDocument();

    fireEvent.click(retry);
    expect(await screen.findByText('recovered.ts')).toBeInTheDocument();
    expect(mockedActivity).toHaveBeenCalledTimes(3);
    expect(mockedActivity.mock.calls[2][1]).toMatchObject({ cursor: 'page-2' });
  });
});
