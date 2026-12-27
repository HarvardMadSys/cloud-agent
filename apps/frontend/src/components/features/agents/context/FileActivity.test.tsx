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
import { expectReady } from '@/test/heldRequest';
import { loadDictionary } from '@/lib/i18n/translate';

vi.mock('@/lib/api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/agents')>()),
  getAgentFileActivity: vi.fn(),
  getAgentFileOperations: vi.fn(),
}));

const mockedActivity = vi.mocked(getAgentFileActivity);
const mockedOperations = vi.mocked(getAgentFileOperations);

function view(overrides: Partial<FileActivityApi> = {}): FileActivityApi {
  return {
    generated_at: '2026-10-31T10:00:00Z',
    totals: {
      files: 2,
      added: 14,
      removed: 5,
      added_unknown_files: 0,
      removed_unknown_files: 1,
      unknown_path_operations: 0,
      incomplete_changes: 0,
      search_unknown_scope: 1,
    },
    filter_counts: { all: 2, read: 1, written: 2, searched: 1, images: 0 },
    coverage: {
      turns: 2,
      attempts: 2,
      events_scanned: 40,
      events_capped: false,
    },
    files: [
      {
        path: '/workspace/src/app.ts',
        name: 'app.ts',
        type_label: 'TS',
        file_kind: 'code',
        reads: 2,
        writes: 1,
        searches: 0,
        images: 0,
        failed: 0,
        pending: 0,
        not_recorded: 0,
        added: 12,
        removed: 5,
        added_unknown_ops: 0,
        removed_unknown_ops: 0,
        operations: 3,
        last_at: '2026-10-31T09:59:00Z',
      },
      {
        path: '/workspace/docs/notes 深い.md',
        name: 'notes 深い.md',
        type_label: 'MD',
        file_kind: 'markup',
        reads: 0,
        writes: 1,
        searches: 0,
        images: 0,
        failed: 0,
        pending: 0,
        not_recorded: 0,
        added: 2,
        removed: 0,
        added_unknown_ops: 0,
        removed_unknown_ops: 1,
        operations: 1,
        last_at: '2026-10-31T08:30:00Z',
      },
    ],
    next_cursor: null,
    ...overrides,
  };
}

function page(): FileOperationsPageApi {
  return {
    total: 2,
    operations: [
      {
        call_id: 'call-2',
        event_id: 9,
        result_event_id: 10,
        attempt_id: 2,
        attempt_no: 2,
        job_id: 'job-2',
        turn_no: 2,
        at: '2026-10-31T09:59:00Z',
        tool: 'Write',
        action: 'write',
        kind: 'write',
        status: 'succeeded',
        path: '/workspace/src/app.ts',
        path_basis: 'cwd_relative',
        added: 12,
        removed: null,
        patch_index: null,
        patch_files: null,
        renamed_to: null,
        subagent: false,
        superseded: false,
        clipped: false,
      },
      {
        call_id: 'call-1',
        event_id: 3,
        result_event_id: null,
        attempt_id: 2,
        attempt_no: 2,
        job_id: 'job-2',
        turn_no: 2,
        at: null,
        tool: 'Read',
        action: 'read',
        kind: 'read',
        status: 'not_recorded',
        path: '/workspace/src/app.ts',
        path_basis: 'cwd_relative',
        added: null,
        removed: null,
        patch_index: null,
        patch_files: null,
        renamed_to: null,
        subagent: false,
        superseded: false,
        clipped: false,
      },
    ],
    next_cursor: null,
  };
}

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
  mockedActivity.mockResolvedValue(view());
  mockedOperations.mockResolvedValue(page());
});

afterEach(cleanup);

describe('FileActivity', () => {
  it('says that the list is incomplete when a change could not be recorded in full', async () => {
    mockedActivity.mockResolvedValue(
      view({ totals: { ...view().totals, files: 549, incomplete_changes: 1 } }),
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

    expect(screen.getByText('Events scanned: 40')).toBeInTheDocument();
    const detail = screen.getByTitle(
      /Recorded events scanned: 40\. Runs: 2\. Attempts: 2\. Net Git diff is not read here\./,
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
    expect(onOpenPoint).toHaveBeenCalledWith({ jobId: 'job-2', turnNo: 2, eventId: 10 });
    fireEvent.click(screen.getAllByRole('button', { name: 'Run' })[0]);
    expect(onOpenTurn).toHaveBeenCalledWith('job-2', 2);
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
      view({
        coverage: {
          turns: 2,
          attempts: 2,
          events_scanned: 20_000,
          events_capped: true,
        },
      }),
    );
    renderSection();
    await screen.findByText('app.ts');
    expect(screen.getByText('newest part of a long history')).toBeInTheDocument();
  });

  it('explains an empty conversation without inventing files', async () => {
    mockedActivity.mockResolvedValue(
      view({
        files: [],
        filter_counts: { all: 0, read: 0, written: 0, searched: 0, images: 0 },
      }),
    );
    renderSection();
    expect(
      await screen.findByText('No recorded file operations in this task yet.'),
    ).toBeInTheDocument();
    expect(screen.queryByText('app.ts')).not.toBeInTheDocument();
  });

  it('distinguishes no match from an empty conversation', async () => {
    mockedActivity.mockResolvedValueOnce(view());
    mockedActivity.mockResolvedValue(
      view({
        files: [],
        filter_counts: { all: 0, read: 0, written: 0, searched: 0, images: 0 },
      }),
    );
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
    mockedOperations.mockResolvedValue({
      ...page(),
      operations: [{ ...page().operations[0], subagent: true }],
    });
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
    mockedOperations.mockResolvedValue({
      ...page(),
      operations: [{ ...page().operations[0], superseded: true }],
    });
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    const detail = await screen.findByTitle(/from an attempt a retry replaced/);
    expect(detail).toHaveTextContent('↻');
    expect(detail.closest('li')).not.toHaveClass('opacity-70');
  });

  it('shows a skipped or cancelled edit in grey and a failed one in the warning amber', async () => {
    const edit = { ...page().operations[0], tool: 'Edit', action: 'edit', kind: 'edit' as const };
    mockedOperations.mockResolvedValue({
      ...page(),
      total: 3,
      operations: [
        { ...edit, call_id: 'e1', event_id: 11, status: 'skipped' as const, added: null },
        { ...edit, call_id: 'e2', event_id: 12, status: 'cancelled' as const, added: null },
        { ...edit, call_id: 'e3', event_id: 13, status: 'failed' as const, added: null },
      ],
    });
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    const skipped = await screen.findByText(/· skipped/);
    expect(skipped.className).not.toMatch(/amber|warning/);
    expect(screen.getByText(/· cancelled/).className).not.toMatch(/amber|warning/);
    expect(screen.getByText(/· failed/)).toHaveClass('text-status-warning');
  });

  it('groups one multi-file patch by its section inside the file', async () => {
    mockedOperations.mockResolvedValue({
      ...page(),
      operations: [
        {
          ...page().operations[0],
          tool: 'apply_patch',
          action: 'apply_patch',
          patch_index: 2,
          patch_files: 3,
        },
      ],
    });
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
    return [0, 1, 2].map((index) => ({
      ...page(),
      operations: [
        {
          ...page().operations[0],
          call_id: `c${index}`,
          event_id: 100 + index,
          at: `2026-10-31T09:0${index}:00Z`,
        },
      ],
      total: 3,
      next_cursor: index < 2 ? `cursor-${index}` : null,
    }));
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
    let releaseStale: (value: FileActivityApi | null) => void = () => {};
    const stale = new Promise<FileActivityApi | null>((resolve) => {
      releaseStale = resolve;
    });
    mockedActivity.mockReturnValueOnce(stale);
    mockedActivity.mockResolvedValueOnce(
      view({
        files: [{ ...view().files[0], path: '/workspace/src/fresh.ts', name: 'fresh.ts' }],
      }),
    );
    renderSection();
    fireEvent.change(screen.getByPlaceholderText('Filter by path…'), {
      target: { value: 'fresh' },
    });
    expect(await screen.findByText('fresh.ts')).toBeInTheDocument();
    expect(mockedActivity).toHaveBeenCalledTimes(2);
    expect(mockedActivity.mock.calls[1][1]).toMatchObject({ q: 'fresh' });

    await act(async () => {
      releaseStale(view());
      await stale;
    });
    expect(screen.queryByText('app.ts')).not.toBeInTheDocument();
    expect(screen.queryByText('notes 深い.md')).not.toBeInTheDocument();
    expect(screen.getByText('fresh.ts')).toBeInTheDocument();
  });

  it('re-reads when the conversation view asks it to refresh', async () => {
    mockedActivity.mockReset();
    mockedActivity.mockResolvedValue(view());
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
      view({
        files: [{ ...view().files[0], path: `/workspace/src/${name}`, name }],
        next_cursor,
      });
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
    mockedActivity.mockResolvedValueOnce(view());
    renderSection();
    expect(await screen.findByText('File activity could not be read.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('app.ts')).toBeInTheDocument();
  });
});

describe('fencing across queries and settlement', () => {
  function pageWith(path: string, extra = {}) {
    return {
      ...page(),
      operations: [{ ...page().operations[0], path, call_id: `call-${path}` }],
      ...extra,
    };
  }

  it('drops a delayed page 2 of query A that resolves after query B started', async () => {
    let releasePage2: (value: FileOperationsPageApi | null) => void = () => {};
    const delayed = new Promise<FileOperationsPageApi | null>((resolve) => {
      releasePage2 = resolve;
    });
    mockedOperations.mockResolvedValueOnce(
      pageWith('/workspace/src/app.ts', { next_cursor: 'a-2' }),
    );
    mockedOperations.mockReturnValueOnce(delayed);
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    await screen.findByText(/recorded operations shown/);
    fireEvent.click(screen.getByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(2));

    mockedActivity.mockResolvedValue(view({ files: [] }));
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
    releasePage2(pageWith('/workspace/src/app.ts'));
    await waitFor(() =>
      expect(screen.queryByText(/of 2 recorded operations/)).not.toBeInTheDocument(),
    );
  });

  it('follows a settlement that keeps the same turn count', async () => {
    const running = {
      ...page(),
      operations: [
        {
          ...page().operations[0],
          call_id: 'pending-write',
          status: 'not_recorded' as const,
          result_event_id: null,
        },
      ],
    };
    const settled = {
      ...page(),
      operations: [
        {
          ...page().operations[0],
          call_id: 'pending-write',
          status: 'succeeded' as const,
          result_event_id: 42,
          added: 4,
        },
      ],
    };
    mockedOperations.mockResolvedValueOnce(running);
    mockedOperations.mockResolvedValueOnce(settled);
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
    let releasePage2: (value: FileOperationsPageApi | null) => void = () => {};
    const delayed = new Promise<FileOperationsPageApi | null>((resolve) => {
      releasePage2 = resolve;
    });
    const first = page();
    const second = {
      ...page(),
      operations: [{ ...page().operations[0], call_id: 'c2', event_id: 500 }],
    };
    const third = {
      ...page(),
      operations: [{ ...page().operations[0], call_id: 'c3', event_id: 501 }],
    };
    mockedOperations.mockResolvedValueOnce({ ...first, next_cursor: 'p2' });
    mockedOperations.mockReturnValueOnce(delayed);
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
    releasePage2(second);
    await waitFor(() =>
      expectReady(screen.getByRole('button', { name: 'Show earlier operations' })),
    );
    mockedOperations.mockResolvedValueOnce(third);
    fireEvent.click(screen.getByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(4));
  });

  it('cancels an in-flight page when the row collapses', async () => {
    let release: (value: FileOperationsPageApi | null) => void = () => {};
    const delayed = new Promise<FileOperationsPageApi | null>((resolve) => {
      release = resolve;
    });
    mockedOperations.mockResolvedValueOnce({ ...page(), next_cursor: 'p2' });
    mockedOperations.mockReturnValueOnce(delayed);
    renderSection();
    await screen.findByText('app.ts');
    fireEvent.click(screen.getByLabelText('Show operations on app.ts'));
    fireEvent.click(await screen.findByRole('button', { name: 'Show earlier operations' }));
    await waitFor(() => expect(mockedOperations).toHaveBeenCalledTimes(2));
    const signal = mockedOperations.mock.calls[1][3];
    expect(signal).toBeInstanceOf(AbortSignal);
    fireEvent.click(screen.getByLabelText('Hide operations on app.ts'));
    await waitFor(() => expect(signal?.aborted).toBe(true));
    release(page());
  });
});

describe('compact bounded panel', () => {
  function manyFiles(count: number) {
    const base = view().files[0];
    return view({
      files: Array.from({ length: count }, (_, index) => ({
        ...base,
        path: `/workspace/src/module_${String(index).padStart(2, '0')}.ts`,
        name: `module_${String(index).padStart(2, '0')}.ts`,
        last_at: '2026-10-31T08:00:00Z',
      })),
      totals: { ...view().totals, files: count },
      next_cursor: 'next-page',
    });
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
    const second = manyFiles(2);
    mockedActivity.mockResolvedValueOnce(manyFiles(2)).mockResolvedValueOnce({
      ...second,
      files: [{ ...second.files[0], path: '/workspace/src/later.ts', name: 'later.ts' }],
      next_cursor: null,
    });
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
  function paged(count: number, cursor: string | null) {
    const base = view().files[0];
    return view({
      files: Array.from({ length: count }, (_, index) => ({
        ...base,
        path: `/workspace/src/page_${String(index).padStart(2, '0')}.ts`,
        name: `page_${String(index).padStart(2, '0')}.ts`,
      })),
      next_cursor: cursor,
    });
  }

  it('re-enables loading after page 2 fails, then loads it', async () => {
    mockedActivity
      .mockResolvedValueOnce(paged(25, 'page-2'))
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(
        view({
          files: [
            { ...view().files[0], path: '/workspace/src/recovered.ts', name: 'recovered.ts' },
          ],
          next_cursor: null,
        }),
      );
    renderSection();
    await screen.findByText('page_00.ts');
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
