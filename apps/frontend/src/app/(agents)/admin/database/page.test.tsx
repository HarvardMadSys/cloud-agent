// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({
    pages: [],
    documents: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { StrictMode } from 'react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { APIError } from '@/lib/utils/errors';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';

/** Answers are kept for the next visit only of an account that is known. */
const signedIn = vi.hoisted(() => ({ account: undefined as string | undefined }));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => signedIn.account,
}));

vi.mock('@/lib/api/adminDatabase', () => ({
  getDatabaseTools: vi.fn(),
  setupPgAdmin: vi.fn(),
  getDatabaseTables: vi.fn(),
  queryDatabase: vi.fn(),
  getDatabaseBackupStatus: vi.fn(async () => ({ enabled: false, available: true })),
  downloadDatabaseBackup: vi.fn(),
}));

import {
  getDatabaseBackupStatus,
  getDatabaseTools,
  setupPgAdmin,
  getDatabaseTables,
  queryDatabase,
  type DatabaseQueryResult,
} from '@/lib/api/adminDatabase';
import type { Configuration } from '@/lib/api/adminConfiguration';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { openAbout } from '../aboutTestFixtures';
import { expectReady, expectWaiting, press } from '@/test/heldRequest';
import { configurationOf } from '@/test/settings';
import { ADMIN_UNANSWERED_CHANGE_MS } from '../adminKept';
import { adminSettingsQuery, forgetAdminReads } from '../adminReads';
import AdminDatabasePage from './page';

const load = vi.mocked(getDatabaseTools);
const setup = vi.mocked(setupPgAdmin);
const loadTables = vi.mocked(getDatabaseTables);
const query = vi.mocked(queryDatabase);
const url = 'https://agents.example.org/agents/api/admin/agent/pgadmin/';
const tables = [
  {
    name: 'jobs',
    columns: [
      { name: 'id', data_type: 'uuid', nullable: false },
      { name: 'title', data_type: 'text', nullable: true },
      { name: 'user_id', data_type: 'bigint', nullable: false },
      { name: 'enabled', data_type: 'boolean', nullable: false },
      { name: 'created_at', data_type: 'timestamp with time zone', nullable: false },
    ],
    primary_key: ['id'],
  },
  {
    name: 'hosts',
    columns: [{ name: 'id', data_type: 'uuid', nullable: false }],
    primary_key: ['id'],
  },
];
const result: DatabaseQueryResult = {
  table: 'jobs',
  columns: ['id', 'title', 'user_id'],
  rows: [['job-one', '<img src=x onerror=alert(1)>', '9223372036854775807']],
  limit: 50,
  offset: 0,
  has_more: true,
  elapsed_ms: 1.2,
  text_limit: 1000,
};

const waiting = { enabled: true, available: false, url: null, setup_required: true };

function fillSetup(confirmation = 'chosen-password-42') {
  fireEvent.change(screen.getByLabelText('Administrator email'), {
    target: { value: 'admin@example.org' },
  });
  fireEvent.change(screen.getByLabelText('Password', { exact: true }), {
    target: { value: 'chosen-password-42' },
  });
  fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: confirmation } });
  fireEvent.click(screen.getByRole('button', { name: 'Set up pgAdmin' }));
}

beforeEach(() => {
  vi.resetAllMocks();
  load.mockResolvedValue({ enabled: true, available: true, url });
  loadTables.mockResolvedValue({ tables });
  query.mockResolvedValue(result);
});
afterEach(cleanup);

describe('Admin Database', () => {
  it('links to pgAdmin and selects Database in the existing admin navigation', async () => {
    render(<AdminDatabasePage />);
    const link = await screen.findByRole('link', { name: /Open pgAdmin/ });
    expect(link).toHaveAttribute('href', url);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('inspects columns and queries with text filters, null operators, and sorting', async () => {
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    expect(screen.getByLabelText('Rows per page')).toHaveTextContent('50 rows');
    fireEvent.click(screen.getByRole('button', { name: 'Columns 5' }));
    const columns = within(screen.getByRole('table', { name: 'Columns in jobs' }));
    expect(columns.getByRole('row', { name: 'user_id bigint No No' })).toBeInTheDocument();
    expect(columns.getByRole('row', { name: 'id uuid No Yes' })).toBeInTheDocument();
    expect(query).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Add filter' }));
    chooseOption(screen.getByLabelText('Column 1'), 'user_id');
    fireEvent.change(screen.getByLabelText('Value 1'), {
      target: { value: '9223372036854775807' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add filter' }));
    chooseOption(screen.getByLabelText('Column 2'), 'title');
    chooseOption(screen.getByLabelText('Operator 2'), 'Is null');
    expect(screen.queryByLabelText('Value 2')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Sort' }));
    chooseOption(screen.getByLabelText('Sort by'), 'title');
    chooseOption(screen.getByLabelText('Sort by'), 'id');
    chooseOption(screen.getByLabelText('Sort direction'), 'Descending');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    await screen.findByRole('table', { name: 'Query results for jobs' });
    expect(query).toHaveBeenCalledWith(
      {
        table: 'jobs',
        filters: [
          { column: 'user_id', operator: 'eq', value: '9223372036854775807' },
          { column: 'title', operator: 'is_null' },
        ],
        order_by: 'id',
        order_direction: 'desc',
        limit: 50,
        offset: 0,
      },
      expect.any(AbortSignal),
    );
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    expect(openAbout('the rows')).toHaveTextContent('A text of more than 1000 characters is cut');
  });

  it('preserves submitted filters when moving forward and backward between pages', async () => {
    query
      .mockResolvedValueOnce(result)
      .mockResolvedValueOnce({ ...result, offset: 50, has_more: false })
      .mockResolvedValueOnce(result);
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Add filter' }));
    chooseOption(screen.getByLabelText('Column 1'), 'title');
    chooseOption(screen.getByLabelText('Operator 1'), 'Contains');
    fireEvent.change(screen.getByLabelText('Value 1'), { target: { value: 'worker%_one' } });
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    await screen.findByRole('table', { name: 'Query results for jobs' });
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    await screen.findByText(/Rows 51–51/);
    expect(query.mock.calls[1][0]).toEqual({ ...query.mock.calls[0][0], offset: 50 });
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Previous page' }));
    await screen.findByText(/Rows 1–1/);
    expect(query.mock.calls[2][0]).toEqual(query.mock.calls[0][0]);
  });

  it('says how many rows there are once the last is read, and only then', async () => {
    const rows = [result.rows[0], result.rows[0]];
    query
      .mockResolvedValueOnce({ ...result, rows })
      .mockResolvedValueOnce({ ...result, rows, offset: 1000, has_more: false })
      .mockResolvedValueOnce({ ...result, rows, has_more: false });
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    expect(await screen.findByText('Rows 1–2')).toBeInTheDocument();
    expect(screen.getByText('1.2 ms')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }));
    expect(await screen.findByText('Rows 1,001–1,002 of 1,002')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    expect(await screen.findByText('2 rows')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Previous page' })).toBeNull();
  });

  it('keeps the rows while they are read again, and says when they were read if that fails', async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 8, 28, 9, 12) });
    onTestFinished(() => {
      vi.useRealTimers();
    });
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    await screen.findByText('job-one');

    let fail: (cause: Error) => void = () => {};
    query.mockReturnValueOnce(new Promise((_, reject) => (fail = reject)));
    vi.setSystemTime(new Date(2026, 8, 28, 9, 30));
    press(screen.getByRole('button', { name: 'Next page' }));
    expect(screen.getByText('job-one')).toBeInTheDocument();
    expectWaiting(screen.getByRole('button', { name: 'Next page' }), query, 2);
    await act(async () => fail(new Error('Query temporarily unavailable')));
    expect(screen.getByText('Could not refresh. Showing 09:12.')).toBeInTheDocument();
    expect(screen.getByText('Query temporarily unavailable')).toBeInTheDocument();
    expect(screen.getByText('Rows 1–1')).toBeInTheDocument();

    query.mockResolvedValueOnce({ ...result, offset: 50, has_more: false });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Rows 51–51 of 51')).toBeInTheDocument();
    expect(query.mock.calls[2][0]).toEqual(query.mock.calls[1][0]);
    expect(screen.queryByText(/^Could not refresh/)).toBeNull();
  });

  it('takes the focus along with a line of the query that comes or goes', async () => {
    render(<AdminDatabasePage />);
    const add = await screen.findByRole('button', { name: 'Add filter' });
    const sort = screen.getByRole('button', { name: 'Sort' });
    press(sort);
    expect(sort).toBeDisabled();
    expect(screen.getByLabelText('Sort by')).toHaveFocus();
    press(screen.getByRole('button', { name: 'Remove sorting' }));
    expect(sort).toHaveFocus();

    // No more than the server takes.
    for (let count = 1; count <= 12; count += 1) {
      press(add);
      expect(screen.getByLabelText(`Column ${count}`)).toHaveFocus();
    }
    expect(add).toBeDisabled();
    press(screen.getByRole('button', { name: 'Remove filter 1' }));
    expect(add).toHaveFocus();
    expect(screen.queryByLabelText('Column 12')).toBeNull();
  });

  it('runs the query without its filters where they match nothing', async () => {
    query.mockResolvedValueOnce({ ...result, rows: [], has_more: false });
    render(<AdminDatabasePage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Sort' }));
    fireEvent.click(screen.getByRole('button', { name: 'Add filter' }));
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    press(await screen.findByRole('button', { name: 'Clear filters' }));
    expect(screen.queryByLabelText('Column 1')).toBeNull();
    expect(screen.getByRole('button', { name: 'Run query' })).toHaveFocus();
    expect(await screen.findByText('job-one')).toBeInTheDocument();
    expect(query).toHaveBeenCalledTimes(2);
    expect(query.mock.calls[1][0]).toMatchObject({ filters: [], order_by: 'id', offset: 0 });
  });

  it('starts another table without the filters and the order of the last one', async () => {
    render(<AdminDatabasePage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Sort' }));
    chooseOption(screen.getByLabelText('Sort by'), 'title');
    chooseOption(screen.getByLabelText('Sort direction'), 'Descending');
    fireEvent.click(screen.getByRole('button', { name: 'Add filter' }));
    chooseOption(screen.getByLabelText('Column 1'), 'title');
    chooseOption(screen.getByLabelText('Rows per page'), '25 rows');
    chooseOption(screen.getByLabelText('Table'), 'hosts');
    expect(screen.queryByLabelText('Column 1')).toBeNull();
    expect(screen.queryByLabelText('Sort by')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    expect(query).toHaveBeenCalledWith(
      {
        table: 'hosts',
        filters: [],
        order_by: null,
        order_direction: 'asc',
        limit: 25,
        offset: 0,
      },
      expect.any(AbortSignal),
    );
  });

  it('has one heading while nothing keeps its tools from working', async () => {
    vi.mocked(getDatabaseBackupStatus).mockResolvedValue({ enabled: true, available: true });
    render(<AdminDatabasePage />);
    await screen.findByRole('link', { name: /Open pgAdmin/ });
    expect(screen.getAllByRole('heading').map((heading) => heading.textContent)).toEqual([
      'Database',
    ]);
  });

  it('offers operators for the column type and explains boolean and timestamp inputs', async () => {
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Add filter' }));
    const operator = screen.getByLabelText('Operator 1');
    expect(optionNames(operator)).not.toContain('Contains');
    chooseOption(screen.getByLabelText('Column 1'), 'title');
    expect(optionNames(operator)).toContain('Contains');
    expect(optionNames(operator)).not.toContain('Greater than');
    chooseOption(operator, 'Contains');
    chooseOption(screen.getByLabelText('Column 1'), 'user_id');
    expect(operator).toHaveTextContent('Equals');
    expect(optionNames(operator)).toContain('Greater than');
    chooseOption(screen.getByLabelText('Column 1'), 'enabled');
    expect(screen.getByText('Use true or false.')).toBeInTheDocument();
    expect(optionNames(operator)).not.toContain('Greater than');
    chooseOption(screen.getByLabelText('Column 1'), 'created_at');
    expect(screen.getByText(/Use an ISO timestamp with a timezone/)).toBeInTheDocument();
  });

  it('retries failed schema and row requests and shows an empty query result', async () => {
    loadTables.mockRejectedValueOnce(new Error('Tables unavailable'));
    query
      .mockRejectedValueOnce(new Error('Query temporarily unavailable'))
      .mockResolvedValueOnce({ ...result, rows: [], has_more: false });
    render(<AdminDatabasePage />);
    await screen.findByText('Tables unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    await screen.findByText('Query temporarily unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText(/No rows matched your query/);
    expect(query.mock.calls[1][0]).toEqual(query.mock.calls[0][0]);
    expect(screen.queryByRole('table', { name: 'Query results for jobs' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Next page' })).toBeNull();
  });

  it('offers refinement when the server pagination boundary is reached', async () => {
    query.mockResolvedValue({ ...result, offset: 100_000, has_more: true });
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    await screen.findByText(/Pagination limit reached/);
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeEnabled();
  });

  it('aborts pending rows when the selected table changes and ignores stale completion', async () => {
    let resolveOld: (value: DatabaseQueryResult) => void = () => {};
    query.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveOld = resolve;
      }),
    );
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    press(screen.getByRole('button', { name: 'Run query' }));
    expectWaiting(screen.getByRole('button', { name: 'Run query' }), query);
    const oldSignal = query.mock.calls[0][1];
    chooseOption(screen.getByLabelText('Table'), 'hosts');
    expect(oldSignal?.aborted).toBe(true);
    expectReady(screen.getByRole('button', { name: 'Run query' }));
    await act(async () => resolveOld(result));
    expect(screen.queryByText('job-one')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    expect(query.mock.calls[1][0]).toMatchObject({ table: 'hosts', filters: [], offset: 0 });
  });

  it('finds a table in a long catalog by searching its menu and queries it as chosen', async () => {
    const many = Array.from({ length: 14 }, (_, index) => ({
      ...tables[1],
      name: `audit_${String(index).padStart(2, '0')}`,
    }));
    loadTables.mockResolvedValue({ tables: [...tables, ...many] });
    render(<AdminDatabasePage />);
    const table = await screen.findByLabelText('Table');
    fireEvent.click(table);
    const search = screen.getByRole('combobox', { name: 'Search…' });
    expect(search).toHaveFocus();
    fireEvent.change(search, { target: { value: 'audit_1' } });
    expect(optionNames(table)).toEqual(['audit_10', 'audit_11', 'audit_12', 'audit_13']);
    fireEvent.click(table);
    fireEvent.change(screen.getByRole('combobox', { name: 'Search…' }), {
      target: { value: 'AUDIT_12' },
    });
    fireEvent.keyDown(screen.getByRole('combobox', { name: 'Search…' }), { key: 'Enter' });
    expect(table).toHaveTextContent('audit_12');
    expect(table).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Sort' }));
    expect(screen.getByLabelText('Sort by')).toHaveTextContent('id');
    chooseOption(screen.getByLabelText('Rows per page'), '25 rows');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    expect(query).toHaveBeenCalledWith(
      {
        table: 'audit_12',
        filters: [],
        order_by: 'id',
        order_direction: 'asc',
        limit: 25,
        offset: 0,
      },
      expect.any(AbortSignal),
    );
  });

  it('clears results on filter or page-size changes and resets pagination', async () => {
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    await screen.findByText('job-one');
    fireEvent.click(screen.getByRole('button', { name: 'Add filter' }));
    expect(screen.queryByText('job-one')).not.toBeInTheDocument();
    chooseOption(screen.getByLabelText('Rows per page'), '200 rows');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    expect(query.mock.calls[1][0]).toMatchObject({ limit: 200, offset: 0 });
  });

  it.each([403])('clears all admin data when a query returns %i', async (status) => {
    query.mockRejectedValue(new APIError('FORBIDDEN', 'Permission revoked', status));
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    await screen.findByText('Admin access required');
    expect(screen.queryByLabelText('Table')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /Open pgAdmin/ })).not.toBeInTheDocument();
  });

  it('aborts a pending row query when another admin endpoint denies access', async () => {
    let rejectTools: (cause: unknown) => void = () => {};
    let resolveRows: (value: DatabaseQueryResult) => void = () => {};
    load.mockReturnValueOnce(
      new Promise((_, reject) => {
        rejectTools = reject;
      }),
    );
    query.mockReturnValueOnce(
      new Promise((resolve) => {
        resolveRows = resolve;
      }),
    );
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    const rowSignal = query.mock.calls[0][1];
    await act(async () => rejectTools(new APIError('FORBIDDEN', 'Permission revoked', 403)));
    await screen.findByText('Admin access required');
    expect(rowSignal?.aborted).toBe(true);
    await act(async () => resolveRows(result));
    expect(screen.queryByText('job-one')).not.toBeInTheDocument();
  });

  it('aborts a pending row query when the page unmounts', async () => {
    query.mockReturnValueOnce(new Promise(() => {}));
    const view = render(<AdminDatabasePage />);
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    view.unmount();
    expect(query.mock.calls[0][1]?.aborted).toBe(true);
  });

  it('loads successfully through StrictMode effect cleanup and restart', async () => {
    render(
      <StrictMode>
        <AdminDatabasePage />
      </StrictMode>,
    );
    await screen.findByLabelText('Table');
    fireEvent.click(screen.getByRole('button', { name: 'Run query' }));
    await screen.findByText('job-one');
  });

  it('explains disabled deployments without showing a dead link', async () => {
    load.mockResolvedValue({ enabled: false, available: false, url: null });
    render(<AdminDatabasePage />);
    await screen.findByText(/pgAdmin has not been enabled/);
    expect(screen.queryByRole('link', { name: /Open pgAdmin/ })).not.toBeInTheDocument();
  });

  describe('the place of its buttons', () => {
    const place = () =>
      screen.getByRole('heading', { level: 1 }).closest('header')!.querySelector('.min-h-8');
    const noBackup = { enabled: true, available: false };

    it('is held while they are read, and goes where there is none', async () => {
      signedIn.account = 'admin-1';
      onTestFinished(() => {
        signedIn.account = undefined;
      });
      const answers: ((tools: typeof waiting) => void)[] = [];
      load.mockImplementation(() => new Promise((resolve) => answers.push(resolve)));
      vi.mocked(getDatabaseBackupStatus).mockResolvedValue(noBackup);
      const { unmount } = render(<AdminDatabasePage />);
      await screen.findByText(/no pg_dump/);
      expect(place()).not.toBeNull();
      await act(async () => answers[0](waiting));
      expect(place()).toBeNull();

      // The next visit knows it from the first, before anything is answered.
      unmount();
      render(<AdminDatabasePage />);
      expect(place()).toBeNull();
    });

    it('stays away while pgAdmin is checked again, and is back with its button', async () => {
      vi.mocked(getDatabaseBackupStatus).mockResolvedValue(noBackup);
      load.mockRejectedValueOnce(new APIError('SERVER_ERROR', 'down', 503));
      render(<AdminDatabasePage />);
      const again = await screen.findByRole('button', { name: 'Check again' });
      await waitFor(() => expect(place()).toBeNull());
      let answer = (_: Awaited<ReturnType<typeof getDatabaseTools>>) => {};
      load.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
      fireEvent.click(again);
      await act(async () => {});
      expect(place()).toBeNull();
      await act(async () => answer({ enabled: true, available: true, url }));
      expect(place()).toContainElement(screen.getByRole('link', { name: /Open pgAdmin/ }));
    });

    it('is kept where the backup has a button', async () => {
      load.mockResolvedValue(waiting);
      render(<AdminDatabasePage />);
      await screen.findByLabelText('Administrator email');
      expect(place()).toContainElement(
        await screen.findByRole('link', { name: 'Allow backup download' }),
      );
    });
  });

  it('names the setting to restore when pgAdmin was set up and its URL cleared (#1720)', async () => {
    load.mockResolvedValue({
      enabled: false,
      available: false,
      url: null,
      restore_url: 'http://pgadmin:5050',
    });
    render(<AdminDatabasePage />);
    const status = await screen.findByText(/pgAdmin was set up for this deployment/);
    expect(status).toHaveTextContent(
      'Set it to http://pgadmin:5050 under Database access in Settings',
    );
    expect(screen.queryByText(/pgAdmin has not been enabled/)).not.toBeInTheDocument();
  });

  it('rechecks an unavailable service and enables the working launch link', async () => {
    load.mockResolvedValueOnce({ enabled: true, available: false, url: null });
    render(<AdminDatabasePage />);
    await screen.findByText(/pgAdmin is temporarily unavailable/);
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    await screen.findByRole('link', { name: /Open pgAdmin/ });
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('does not ask for the status again once the page has gone', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      load.mockResolvedValue({ enabled: true, available: false, url: null });
      const view = render(<AdminDatabasePage />);
      view.unmount();
      await act(async () => vi.advanceTimersByTimeAsync(10_000));
      expect(load).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('allows the first admin to choose credentials and polls until pgAdmin starts', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      load
        .mockResolvedValueOnce(waiting)
        .mockResolvedValueOnce({ ...waiting, setup_required: false });
      setup.mockResolvedValue({
        enabled: true,
        available: false,
        url: null,
        setup_required: false,
      });
      render(<AdminDatabasePage />);
      await screen.findByLabelText('Administrator email');
      expect(screen.queryByRole('link', { name: /Open pgAdmin/ })).not.toBeInTheDocument();
      fillSetup();
      await screen.findByText(/Starting pgAdmin/);
      expect(setup).toHaveBeenCalledWith(
        'admin@example.org',
        'chosen-password-42',
        expect.any(AbortSignal),
      );
      expect(screen.queryByLabelText('Password', { exact: true })).not.toBeInTheDocument();
      // Still starting after setup: only the page's next status poll finds it ready.
      await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
      expect(screen.queryByRole('link', { name: /Open pgAdmin/ })).not.toBeInTheDocument();
      await act(async () => vi.advanceTimersByTimeAsync(3000));
      await screen.findByRole('link', { name: /Open pgAdmin/ });
      expect(load).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it('requires matching passwords before submitting credentials', async () => {
    load.mockResolvedValue(waiting);
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Administrator email');
    fillSetup('different-password');
    expect(screen.getByRole('alert')).toHaveTextContent('The passwords must match.');
    expect(setup).not.toHaveBeenCalled();
  });

  it('rechecks status when another administrator has already completed setup', async () => {
    load.mockResolvedValueOnce(waiting);
    setup.mockRejectedValue(new APIError('CONFLICT', 'Already configured', 409));
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Administrator email');
    fillSetup();
    await screen.findByRole('link', { name: /Open pgAdmin/ });
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('removes the setup form when admin access is revoked during submission', async () => {
    load.mockResolvedValue(waiting);
    setup.mockRejectedValue(new APIError('FORBIDDEN', 'Permission revoked', 403));
    render(<AdminDatabasePage />);
    await screen.findByLabelText('Administrator email');
    fillSetup();
    await screen.findByText('Admin access required');
    expect(screen.queryByLabelText('Administrator email')).not.toBeInTheDocument();
  });

  it('aborts pending setup when the page unmounts', async () => {
    load.mockResolvedValue(waiting);
    setup.mockReturnValueOnce(new Promise(() => {}));
    const view = render(<AdminDatabasePage />);
    await screen.findByLabelText('Administrator email');
    fillSetup();
    view.unmount();
    expect(setup.mock.calls[0][2]?.aborted).toBe(true);
  });

  it('has the shared settings read again after the server had time to end a setup left', async () => {
    load.mockResolvedValue(waiting);
    setup.mockImplementationOnce(
      (_email, _password, signal) =>
        new Promise((_, reject) => {
          signal?.addEventListener('abort', () => reject(signal.reason));
        }),
    );
    const view = render(<AdminDatabasePage />);
    await screen.findByLabelText('Administrator email');
    vi.useFakeTimers();
    onTestFinished(() => {
      vi.useRealTimers();
      forgetAdminReads();
    });
    fillSetup();
    view.unmount();
    await act(async () => vi.advanceTimersByTimeAsync(1));
    // Read while the server was still at work, so perhaps from before it saved the address.
    const { queryKey } = adminSettingsQuery(undefined);
    appQueryClient.setQueryData<Configuration>(queryKey, configurationOf());
    expect(appQueryClient.getQueryState(queryKey)?.isInvalidated).toBe(false);
    await act(async () => vi.advanceTimersByTimeAsync(ADMIN_UNANSWERED_CHANGE_MS));
    expect(appQueryClient.getQueryState(queryKey)?.isInvalidated).toBe(true);
  });
});
