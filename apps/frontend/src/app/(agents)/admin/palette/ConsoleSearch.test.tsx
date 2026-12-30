// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { AccountEntry } from '@/lib/api/accounts';
import { allocation } from '@/test/adminOverview';
import { defaultRunningTurns } from '@/test/accounts';
import { deferred } from '@/test/deferred';
import { configurationOf } from '@/test/settings';

// Answers are kept for an account.
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'administrator',
}));
vi.mock('@/lib/api/accountLookup', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accountLookup')>()),
  findAccounts: vi.fn(),
}));
vi.mock('@/lib/api/adminConfiguration', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
}));
vi.mock('@/lib/api/compute', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/compute')>()),
  getComputeServers: vi.fn(),
}));
vi.mock('@/lib/api/admin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(),
}));

import { findAccounts } from '@/lib/api/accountLookup';
import { getAgentRunnerHosts } from '@/lib/api/admin';
import { getConfiguration } from '@/lib/api/adminConfiguration';
import { getComputeServers } from '@/lib/api/compute';
import { emptyAdminAnswers } from '../adminKept';
import { provideValuesOnScreen } from '../settings/valuesOnScreen';
import { ConsoleSearch } from './ConsoleSearch';
import { USERS_DELAY_MS } from './useUsersFound';

function account(id: string, name: string | null, more: Partial<AccountEntry> = {}): AccountEntry {
  return {
    id,
    email: `${id}@example.test`,
    email_verified: true,
    status: 'active',
    is_admin: false,
    waitlist: { status: 'approved', version: 1 } as AccountEntry['waitlist'],
    created_at: '2026-09-01T00:00:00Z',
    running_turns: defaultRunningTurns,
    identity: { label: `${id}@example.test`, user_name: name } as AccountEntry['identity'],
    ...more,
  };
}

const host = (id: string, status: string) => ({ host: id, status, retained_groups: 0 });

/** The answer to each search of the users, by its words. */
let searches: Map<string, ReturnType<typeof deferred<AccountEntry[]>>>;

beforeEach(() => {
  vi.useFakeTimers();
  emptyAdminAnswers();
  searches = new Map();
  vi.mocked(findAccounts).mockImplementation((words) => {
    const answer = deferred<AccountEntry[]>();
    searches.set(words, answer);
    return answer.promise.then((accounts) => ({ accounts }));
  });
  vi.mocked(getConfiguration).mockResolvedValue(configurationOf());
  vi.mocked(getComputeServers).mockResolvedValue({
    allocations: [],
    hosts: [host('elm', 'online'), host('maple', 'offline')],
    active_host: null,
    observed_at: '2026-12-29T00:00:00Z',
  } as never);
  vi.mocked(getAgentRunnerHosts).mockResolvedValue({ hosts: [], execution_profile: null } as never);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

function Search() {
  const [query, setQuery] = useState('');
  return <ConsoleSearch query={query} onQuery={setQuery} onClose={() => {}} />;
}

const open = () => act(async () => render(<Search />));
const type = (text: string) =>
  fireEvent.change(screen.getByRole('combobox'), { target: { value: text } });
const pause = () => act(() => vi.advanceTimersByTimeAsync(USERS_DELAY_MS));
const answer = (words: string, ...accounts: AccountEntry[]) =>
  act(async () => searches.get(words)!.resolve(accounts));
const rows = (name: string) => {
  const group = screen.queryByRole('group', { name });
  return group ? [...group.querySelectorAll('[role=option]')].map((row) => row.textContent) : null;
};
const headings = () => screen.getAllByRole('group').map((one) => one.firstChild?.textContent);

it('goes by the values on screen, saved or not, while a page shows them', async () => {
  const takeBack = provideValuesOnScreen(({ key }) =>
    key === 'accounts.email_provider' ? 'tencent_ses' : undefined,
  );
  await open();
  type('accounts.tencent_ses_region');
  expect(rows('Settings')).toEqual([expect.stringContaining('Region')]);
  takeBack();
  // By the saved ones it is not in use, so the search leads to what brings it.
  type('tencent_ses_region');
  expect(rows('Settings')).toEqual([expect.stringContaining('Send email with')]);
});

it('shows only the pages until something is typed, and reads settings and servers as it opens', async () => {
  await open();
  expect(headings()).toEqual(['Pages']);
  expect(getConfiguration).toHaveBeenCalledOnce();
  expect(getComputeServers).toHaveBeenCalledOnce();
  type('m');
  expect(headings()).toEqual(['Pages', 'Settings', 'Servers']);
  expect(rows('Servers')).toEqual(['mapleOffline', 'elmOnline']);
  await pause();
  expect(findAccounts).not.toHaveBeenCalled();
});

it('has the last answers at once when it opens again, and reads them again', async () => {
  const first = await open();
  first.unmount();
  vi.mocked(getConfiguration).mockReturnValue(new Promise(() => {}));
  vi.mocked(getComputeServers).mockReturnValue(new Promise(() => {}));
  await open();
  type('elm');
  expect(rows('Servers')).toEqual(['elmOnline']);
  expect(getConfiguration).toHaveBeenCalledTimes(2);
  expect(getComputeServers).toHaveBeenCalledTimes(2);
});

it('finds a cloud server by the ID of its host, as the Servers page does', async () => {
  vi.mocked(getComputeServers).mockResolvedValue({
    allocations: [allocation('cloudlab-node-0'), allocation('cloudlab-node-1')],
    hosts: [],
    active_host: null,
    observed_at: '2026-12-29T00:00:00Z',
  } as never);
  await open();
  type('node-0-host');
  expect(rows('Servers')).toEqual(['cloudlab-node-0Awaiting agent']);
});

it('says that it reads a list again, or could not, before it says that nothing matches', async () => {
  (await open()).unmount();
  const again = deferred<never>();
  vi.mocked(getComputeServers).mockReturnValue(again.promise);
  await open();
  type('q8');
  await pause();
  await answer('q8');
  expect(screen.getByText('Searching…').parentElement).toHaveTextContent(/^Servers/);
  expect(screen.queryByText('Nothing matches.')).not.toBeInTheDocument();
  await act(async () => again.reject(new Error('Out of reach')));
  const failure = 'Could not refresh the servers: Out of reach';
  expect(screen.getByText(failure)).toBeVisible();
  expect(screen.queryByText('Nothing matches.')).not.toBeInTheDocument();
  // Also beside what the last answer has.
  type('elm');
  expect(rows('Servers')).toEqual(['elmOnline']);
  expect(screen.getByText(failure)).toBeVisible();
});

it('says that the users found before could not be searched again', async () => {
  await open();
  type('ada');
  await pause();
  await answer('ada', account('ada', 'Ada Marsh'));
  type('q8');
  await pause();
  type('ada');
  await pause();
  expect(rows('Users')).toEqual(['Ada Marshada@example.test']);
  await act(async () => searches.get('ada')!.reject(new Error('Out of reach')));
  expect(rows('Users')).toEqual(['Ada Marshada@example.test']);
  expect(screen.getByText('Could not search the users: Out of reach')).toBeVisible();
});

it('asks for one user more than it shows once typing pauses, from two letters on', async () => {
  await open();
  for (const words of ['a', 'ad', 'ada']) type(words);
  expect(screen.getByText('Searching…')).toBeVisible();
  await pause();
  expect(findAccounts).toHaveBeenCalledOnce();
  expect(findAccounts).toHaveBeenCalledWith('ada', 7, expect.any(AbortSignal));
  await answer('ada', account('ada', 'Ada Marsh'), account('ada2', null, { status: 'suspended' }));
  expect(rows('Users')).toEqual(['Ada Marshada@example.test', 'ada2@example.testSuspended']);
  expect(screen.getByText('Ada Marsh').closest('a')).toHaveAttribute('href', '/admin/users/ada');
});

it('never puts the answer to older words in the place of a newer one', async () => {
  await open();
  type('ad');
  await pause();
  type('ada');
  await pause();
  await answer('ada', account('ada', 'Ada Marsh'));
  expect(rows('Users')).toEqual(['Ada Marshada@example.test']);
  await answer('ad', account('brad', 'Brad Holt'));
  expect(rows('Users')).toEqual(['Ada Marshada@example.test']);
});

it('keeps the users that still match while it asks again', async () => {
  await open();
  type('ad');
  await pause();
  await answer('ad', account('ada', 'Ada Marsh'), account('brad', 'Brad Holt'));
  expect(rows('Users')).toHaveLength(2);
  type('ada');
  expect(rows('Users')).toEqual(['Ada Marshada@example.test']);
  // Also once the server has been asked, until it answers.
  await pause();
  expect(searches.has('ada')).toBe(true);
  expect(rows('Users')).toEqual(['Ada Marshada@example.test']);
  type('adx');
  expect(rows('Users')).toBeNull();
  expect(screen.getByText('Searching…')).toBeVisible();
  await pause();
  await answer('adx');
  expect(screen.getAllByText('Nothing matches.').length).toBeGreaterThan(0);
});

it('says what it could not read', async () => {
  vi.mocked(getConfiguration).mockRejectedValue(new Error('Out of reach'));
  await open();
  type('memory');
  expect(screen.getByText('Could not read the settings: Out of reach')).toBeVisible();
  await pause();
  await act(async () => searches.get('memory')!.reject(new Error('Out of reach')));
  expect(screen.getByText('Could not search the users: Out of reach')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('Could not search the users: Out of reach');
  expect(screen.queryByText('Nothing matches.')).not.toBeInTheDocument();
});

it('shows six users and the way to all of them, with the words that found them', async () => {
  await open();
  type('m&h %');
  await pause();
  const seven = Array.from({ length: 7 }, (_, at) => account(`m${at}`, `M&H % ${at}`));
  await answer('m&h %', ...seven.slice(0, 6));
  expect(rows('Users')).toHaveLength(6);
  type('m&h');
  await pause();
  await answer('m&h', ...seven);
  expect(rows('Users')).toHaveLength(7);
  expect(rows('Users')!.at(-1)).toBe('More in Users');
  expect(screen.getByText('More in Users').closest('a')).toHaveAttribute(
    'href',
    '/admin/users?q=m%26h',
  );
  // Nothing says how many there are for the next words before the server does.
  type('m&h %');
  expect(rows('Users')).toHaveLength(6);
  expect(screen.queryByText('More in Users')).not.toBeInTheDocument();
});

it('puts the person whose name or email begins with the words before a setting that has them inside', async () => {
  await open();
  type('ada');
  expect(rows('Settings')).toEqual([expect.stringContaining('Metadata timeout')]);
  await pause();
  await answer('ada', account('nadar', 'Nadar Holt'), account('ada', 'Marsh'));
  expect(headings()).toEqual(['Users', 'Settings']);
  expect(rows('Users')).toEqual(['Marshada@example.test', 'Nadar Holtnadar@example.test']);
  expect(screen.getAllByRole('option')[0]).toHaveAttribute('aria-selected', 'true');
  // The domain is everyone's, and no name.
  type('exam');
  await pause();
  await answer('exam', account('elm', 'Elm Holt'));
  expect(headings().at(-1)).toBe('Users');
});

it('opens the user who comes first for the last words after an Enter, not one from before', async () => {
  const opened: (string | null)[] = [];
  const see = (event: MouseEvent) => {
    opened.push((event.target as Element).closest('a')!.getAttribute('href'));
    event.preventDefault();
  };
  document.addEventListener('click', see);
  await open();
  type('qq');
  await pause();
  const old = account('old', 'Xqqzed Holt');
  await answer('qq', old);
  type('qqz');
  expect(rows('Users')).toEqual(['Xqqzed Holtold@example.test']);
  fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' });
  await pause();
  expect(opened).toEqual([]);
  await answer('qqz', old, account('new', 'Qqz Marsh'));
  document.removeEventListener('click', see);
  expect(opened).toEqual(['/admin/users/new']);
});

it('puts the user whose whole email is typed first', async () => {
  await open();
  type('ada@example.test');
  await pause();
  await answer(
    'ada@example.test',
    account('nada', 'Nada Holt'),
    account('x.ada', 'Xaver Holt'),
    account('ada', 'Marsh'),
  );
  expect(rows('Users')).toEqual([
    'Marshada@example.test',
    'Xaver Holtx.ada@example.test',
    'Nada Holtnada@example.test',
  ]);
});

it('keeps a user that the server found by what the row does not show', async () => {
  await open();
  type('5550100');
  await pause();
  await answer('5550100', account('ada', 'Ada Marsh'));
  expect(rows('Users')).toEqual(['Ada Marshada@example.test']);
});
