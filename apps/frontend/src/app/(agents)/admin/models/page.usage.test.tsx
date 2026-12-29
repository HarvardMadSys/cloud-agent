// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import * as api from '@/lib/api/adminOperatorModels';
import { expectReady } from '@/test/heldRequest';

import { openAbout } from '../aboutTestFixtures';
import { utcDay } from './connectionForm';
import {
  PRICED,
  PROVIDED_ID,
  providedConnection,
  providedList,
  refusal,
} from './modelsTestFixtures';
import AdminModelsPage from './page';
import { defaultRunningTurns } from '@/test/accounts';

vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(async () => ({ revision: 1, definitions: [], values: {} })),
}));
vi.mock('@/lib/api/adminOperatorModels', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminOperatorModels')>()),
  listOperatorModelConnections: vi.fn(),
  createOperatorModelConnection: vi.fn(),
  updateOperatorModelConnection: vi.fn(),
  refreshOperatorModels: vi.fn(),
  deleteOperatorModelConnection: vi.fn(),
  getOperatorModelUsage: vi.fn(),
}));

function used(overrides: Partial<api.OperatorModelUsageRow> = {}): api.OperatorModelUsageRow {
  return {
    day: '2026-11-12',
    account_id: 'acct_ada',
    email: 'ada@example.com',
    model: 'house-fast',
    requests: 42,
    cost_microusd: 1_250_042,
    input_tokens: 400_000,
    cache_read_tokens: 300_000,
    cache_write_tokens: 0,
    output_tokens: 9_000,
    estimated_requests: 0,
    ...overrides,
  };
}

const TABLE = 'Usage by day, account and model';

async function openUsage() {
  fireEvent.click(await screen.findByRole('button', { name: 'Usage by day of House models' }));
  return screen.findByRole('dialog', { name: 'Usage by day of House models' });
}

function rowTexts(table: HTMLElement): string[][] {
  return within(table)
    .getAllByRole('row')
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole('cell')
        .map((cell) => cell.textContent ?? ''),
    );
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
    providedList([providedConnection(PRICED)]),
  );
  vi.mocked(api.getOperatorModelUsage).mockResolvedValue(NOTHING);
});
afterEach(cleanup);

const NOTHING: api.OperatorModelUsage = { rows: [], truncated: false };
/** What the page itself reads: the last seven days, for the line under the name. */
const WEEK = { from: utcDay(6), to: utcDay() };

describe('what a connection cost in the last seven days', () => {
  const line = async (text: string) =>
    expect(
      await within(await screen.findByRole('region', { name: 'House models' })).findByText(text),
    ).toBeInTheDocument();

  it('is added up over days, accounts and models', async () => {
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({
      rows: [used(), used({ day: '2026-11-11', cost_microusd: 2_000_000 })],
      truncated: false,
    });
    render(<AdminModelsPage />);
    await line('Estimated cost in the last 7 days: $3.25');
    expect(vi.mocked(api.getOperatorModelUsage).mock.calls[0].slice(0, 2)).toEqual([
      PROVIDED_ID,
      WEEK,
    ]);
  });

  it('is only a lower bound when the server did not send every row', async () => {
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({ rows: [used()], truncated: true });
    render(<AdminModelsPage />);
    await line('Estimated cost in the last 7 days: more than $1.25');
  });

  it('says which models it leaves out, where some have no listed price', async () => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(
      providedList([providedConnection({ prices: { 'house-fast': PRICED.prices['house-fast'] } })]),
    );
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({
      rows: [used(), used({ model: 'house-deep', cost_microusd: 0 })],
      truncated: false,
    });
    render(<AdminModelsPage />);
    await line('Estimated cost in the last 7 days: $1.25, only models with a listed price');
    const usage = await openUsage();
    expect(
      within(usage).getByText('The cost leaves out models without a listed price.'),
    ).toBeInTheDocument();
  });

  it('gives way to the number of requests where no price is listed', async () => {
    vi.mocked(api.listOperatorModelConnections).mockResolvedValue(providedList());
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({
      rows: [used({ requests: 1_200, cost_microusd: 0 })],
      truncated: false,
    });
    render(<AdminModelsPage />);
    await line('Requests in the last 7 days: 1,200');

    cleanup();
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({
      rows: [used({ requests: 1_300, cost_microusd: 0 })],
      truncated: true,
    });
    render(<AdminModelsPage />);
    await line('Requests in the last 7 days: more than 1,300');
  });

  it('says that it could not be read, and leaves the connection as it is', async () => {
    vi.mocked(api.getOperatorModelUsage).mockRejectedValue(
      refusal('SERVER_ERROR', 'HTTP 500', 500),
    );
    render(<AdminModelsPage />);
    await line('Could not read the last 7 days');
    expect(screen.getByRole('table', { name: 'Models of House models' })).toBeInTheDocument();
  });
});

function account(id: string, email: string | null): AccountEntry {
  return {
    id,
    email,
    email_verified: true,
    status: 'active',
    is_admin: false,
    waitlist: {
      status: 'approved',
      purpose: '',
      review_reason: null,
      version: 1,
      submitted_at: null,
      reviewed_at: null,
    },
    created_at: '2026-11-01T00:00:00Z',
    running_turns: defaultRunningTurns,
  };
}

describe('what was used of a connection', () => {
  it('reads a date range and lists requests, tokens and cost per day, account and model', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [account('acct_ada', 'ada@example.com'), account('acct_bob', null)],
    });
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({
      rows: [
        used(),
        used({
          day: '2026-11-11',
          account_id: 'acct_bob',
          email: '',
          model: 'house-deep',
          requests: 3,
          cost_microusd: 4_200,
          input_tokens: 1_500,
          cache_read_tokens: 0,
          output_tokens: 20,
        }),
      ],
      truncated: false,
    });
    render(<AdminModelsPage />);
    const usage = await openUsage();
    expect(within(usage).getByLabelText('From (UTC day)')).toHaveValue(utcDay(6));
    expect(within(usage).getByLabelText('To (UTC day)')).toHaveValue(utcDay());
    fireEvent.change(within(usage).getByLabelText('From (UTC day)'), {
      target: { value: '2026-11-01' },
    });
    fireEvent.change(within(usage).getByLabelText('To (UTC day)'), {
      target: { value: '2026-11-12' },
    });
    fireEvent.click(within(usage).getByRole('button', { name: 'Show usage' }));
    await waitFor(() =>
      expect(vi.mocked(api.getOperatorModelUsage).mock.lastCall?.slice(0, 2)).toEqual([
        PROVIDED_ID,
        { from: '2026-11-01', to: '2026-11-12' },
      ]),
    );
    const table = await within(usage).findByRole('table', { name: TABLE });
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((header) => header.textContent),
    ).toEqual([
      'Day (UTC)',
      'Account',
      'Model',
      'Requests',
      'Input tokens',
      'Cached tokens',
      'Output tokens',
      'Cost',
    ]);
    expect(await within(table).findByRole('link', { name: 'ada@example.com' })).toHaveAttribute(
      'href',
      '/admin/users/acct_ada',
    );
    expect(rowTexts(table)).toEqual([
      // A fraction of a cent is still what was recorded.
      [
        '2026-11-12',
        'ada@example.com',
        'house-fast',
        '42',
        '400,000',
        '300,000',
        '9,000',
        '$1.2500',
      ],
      ['2026-11-11', 'Unnamed user acct_bob', 'house-deep', '3', '1,500', '0', '20', '$0.0042'],
    ]);
    expect(within(usage).queryByText(/More rows matched/)).not.toBeInTheDocument();
    expect(table).not.toHaveTextContent(/estimated/i);
    // The same rows, added up.
    expect(within(usage).getByText('$1.25')).toBeInTheDocument();
    expect(within(usage).getByText('45')).toBeInTheDocument();
  });

  it('says how many requests were recorded by estimate, and what that means', async () => {
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({
      rows: [used({ estimated_requests: 2 }), used({ day: '2026-11-11', requests: 1_200 })],
      truncated: false,
    });
    render(<AdminModelsPage />);
    const usage = await openUsage();
    fireEvent.click(within(usage).getByRole('button', { name: 'Show usage' }));
    const table = await within(usage).findByRole('table', { name: TABLE });
    expect(rowTexts(table).map((row) => row[3])).toEqual(['42 2 estimated', '1,200']);
    expect(openAbout('Usage by day')).toHaveTextContent(
      'A request marked as estimated had an answer that named no usage.',
    );
  });

  it('shows tokens written to the cache beside the ones read from it', async () => {
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({
      rows: [used({ cache_write_tokens: 12_000 }), used({ day: '2026-11-11' })],
      truncated: false,
    });
    render(<AdminModelsPage />);
    const usage = await openUsage();
    fireEvent.click(within(usage).getByRole('button', { name: 'Show usage' }));
    const table = await within(usage).findByRole('table', { name: TABLE });
    expect(rowTexts(table).map((row) => row[5])).toEqual([
      '300,000 12,000 written to cache',
      '300,000',
    ]);
  });

  it('says when more rows matched than are shown, and when none did', async () => {
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({ rows: [used()], truncated: true });
    render(<AdminModelsPage />);
    const usage = await openUsage();
    expect(
      await within(usage).findByText(
        'More rows matched than are shown. Choose a shorter range to see the rest.',
      ),
    ).toBeInTheDocument();
    await waitFor(() => expectReady(within(usage).getByRole('button', { name: 'Show usage' })));
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue(NOTHING);
    fireEvent.click(within(usage).getByRole('button', { name: 'Show usage' }));
    expect(
      await within(usage).findByText('No usage was recorded in these days.'),
    ).toBeInTheDocument();
    expect(within(usage).queryByRole('table')).not.toBeInTheDocument();
  });

  it('opens with the seven days the page has read, reads them again, and will not ask for a range that ends before it starts', async () => {
    render(<AdminModelsPage />);
    const usage = await openUsage();
    expect(
      await within(usage).findByText('No usage was recorded in these days.'),
    ).toBeInTheDocument();
    vi.mocked(api.getOperatorModelUsage).mockResolvedValue({ rows: [used()], truncated: false });
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    await waitFor(() => expect(usage).not.toBeInTheDocument());
    const again = await openUsage();
    expect(await within(again).findByText('$1.25')).toBeInTheDocument();
    // The line under the name says the same as the dialog.
    expect(await screen.findByText('Estimated cost in the last 7 days: $1.25')).toBeInTheDocument();
    fireEvent.change(within(again).getByLabelText('From (UTC day)'), {
      target: { value: '2026-11-12' },
    });
    fireEvent.change(within(again).getByLabelText('To (UTC day)'), {
      target: { value: '2026-11-01' },
    });
    expect(within(again).getByRole('button', { name: 'Show usage' })).toBeDisabled();
    expect(
      within(again).getByText('Choose a first day that is not after the last day.'),
    ).toBeInTheDocument();
  });

  it('says what went wrong when the usage cannot be read', async () => {
    vi.mocked(api.getOperatorModelUsage).mockRejectedValue(
      refusal('invalid_usage_range', 'Choose a range of at most 92 days.', 422),
    );
    render(<AdminModelsPage />);
    const usage = await openUsage();
    fireEvent.click(within(usage).getByRole('button', { name: 'Show usage' }));
    expect(await within(usage).findByRole('alert')).toHaveTextContent(
      'Choose a range of at most 92 days.',
    );
  });
});
