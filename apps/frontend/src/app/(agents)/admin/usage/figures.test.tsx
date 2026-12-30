// @vitest-environment jsdom
// Every figure of the page, on one answer. The values were read off the page as it was before it
// took the console's shared parts, and must not change with how they are drawn.
import '@testing-library/jest-dom/vitest';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [],
    values: {},
    secret_configured: {},
    setup: { required: false, groups: [], bootstrap_missing: [] },
  }),
}));
vi.mock('next/navigation', async () =>
  (await import('../searchParamsTestFixtures')).navigationMock(),
);
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-1',
}));
vi.mock('@/lib/api/adminUsage', () => ({ getAdminUsage: vi.fn() }));
vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { getAdminUsage, type AdminUsage } from '@/lib/api/adminUsage';
import { saveFile } from '@/lib/saveFile';
import { usageAnswer } from '../../../../../e2e/adminUsageFixtures';
import { search } from '../searchParamsTestFixtures';
import AdminUsagePage from './page';

const SINCE = '2026-09-03T09:00:00.000Z';
const UNTIL = '2026-09-10T09:00:00.000Z';

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['Date'], now: Date.parse(UNTIL) });
  vi.mocked(getAdminUsage).mockReset();
  vi.mocked(saveFile).mockReset();
  search.value = `since=${SINCE}&until=${UNTIL}`;
  vi.mocked(getAdminUsage).mockImplementation(async (filters) => {
    const params = new URLSearchParams({ since: filters.since!, until: filters.until! });
    return usageAnswer(params).answer as AdminUsage;
  });
  render(<AdminUsagePage />);
  await waitFor(() => expect(getAdminUsage).toHaveBeenCalledTimes(2));
  await screen.findAllByRole('term');
});

afterEach(() => vi.useRealTimers());

const words = (element: Element) => element.textContent!.replace(/\s+/g, ' ').trim();

it('the headline figures, their exact values, changes and notes', async () => {
  const strip = screen.getByLabelText('Totals');
  await within(strip).findByText(/from 700/);
  const figures = [...strip.children].map((figure) => {
    const [value, note] = figure.querySelectorAll('dd');
    const exact = value.querySelector('[title]')?.getAttribute('title') ?? null;
    const change = note.querySelector('[title]')?.getAttribute('title') ?? null;
    return [words(figure.querySelector('dt')!), words(value), exact, words(note), change];
  });
  expect(figures).toEqual([
    ['Turns', '490', null, 'from 7 in the previous 7 days', 'Previous 7 days: 7 (70×)'],
    [
      'Input tokens',
      '19.6M',
      '19,600,000',
      'from 700 in the previous 7 days · 50% cached',
      'Previous 7 days: 700 (28,000×)',
    ],
    [
      'Output tokens',
      '490K',
      '490,000',
      'from 18 in the previous 7 days',
      'Previous 7 days: 18 (27,222×)',
    ],
    [
      'Estimated cost',
      '$48.32',
      '$48.31525',
      'from $0.12 in the previous 8 UTC days, Aug 26 – Sep 2 · provided models · whole UTC days',
      'Previous 8 UTC days, Aug 26 – Sep 2: $0.12 (403×)',
    ],
  ]);
});

it('the days, by each measure', () => {
  const read = () =>
    screen.getAllByRole('link', { name: /^Sep \d+/ }).map((day) => day.getAttribute('aria-label'));
  const measured = Object.fromEntries(
    ['Turns', 'Input tokens', 'Output tokens'].map((name) => {
      fireEvent.click(
        within(screen.getByRole('group', { name: 'Chart' })).getByRole('button', { name }),
      );
      return [name, read()];
    }),
  );
  expect(measured).toEqual({
    Turns: [
      'Sep 3 · 40 turns',
      'Sep 4 · 50 turns',
      'Sep 5 · 60 turns',
      'Sep 6 · 70 turns',
      'Sep 7 · 80 turns',
      'Sep 8 · 90 turns',
      'Sep 9 · 100 turns',
    ],
    'Input tokens': [
      'Sep 3 · 1.6M · 40 turns',
      'Sep 4 · 2M · 50 turns',
      'Sep 5 · 2.4M · 60 turns',
      'Sep 6 · 2.8M · 70 turns',
      'Sep 7 · 3.2M · 80 turns',
      'Sep 8 · 3.6M · 90 turns',
      'Sep 9 · 4M · 100 turns',
    ],
    'Output tokens': [
      'Sep 3 · 40K · 40 turns',
      'Sep 4 · 50K · 50 turns',
      'Sep 5 · 60K · 60 turns',
      'Sep 6 · 70K · 70 turns',
      'Sep 7 · 80K · 80 turns',
      'Sep 8 · 90K · 90 turns',
      'Sep 9 · 100K · 100 turns',
    ],
  });
});

it('the rows of both rankings, and their files', async () => {
  const cells = (name: string) => {
    const region = within(screen.getByRole('region', { name }));
    const heads = region.getAllByRole('columnheader').map(words);
    return region
      .getAllByRole('row')
      .slice(1)
      .map((row) => [
        row.getAttribute('title'),
        ...['Turns', 'Tokens', 'Est. cost'].map((head) => words(row.children[heads.indexOf(head)])),
      ]);
  };
  expect({ users: cells('Users'), models: cells('Models') }).toEqual({
    users: [
      [
        '01JF8Z6Q3V0R5K7N2M4P6T8W9Y\n200 turns · 8,200,000 tokens reported · 41% of the selection\n$21.40 estimated cost',
        '200',
        '8.2M',
        '$21.4000',
      ],
      [
        'a-very-long-account-identifier-for-a-visiting-researcher\nSuspended\n140 turns · 5,740,000 tokens reported · 29% of the selection\n$12.91525 estimated cost',
        '140',
        '5.74M',
        '$12.9153',
      ],
      [
        '01JF8Z6Q3V0R5K7N2M4P6T8WAB\nAccess withdrawn\n80 turns · 3,280,000 tokens reported · 16% of the selection\n$0.004 estimated cost',
        '80',
        '3.28M',
        '$0.0040',
      ],
      [
        'Other · 21 users\n30 turns · 1,230,000 tokens reported · 6% of the selection\nThe users after the first 3, added together; they are not one filter.',
        '30',
        '1.23M',
        '—',
      ],
    ],
    models: [
      [
        'claude-sonnet-4-5-20250929\n200 turns · 8,200,000 tokens reported · 41% of the selection\n$48.31525 estimated cost',
        '200',
        '8.2M',
        '$48.3153',
      ],
      [
        'anthropic/claude-opus-4-1-thinking\n140 turns · 5,740,000 tokens reported · 29% of the selection',
        '140',
        '5.74M',
        '—',
      ],
    ],
  });
  fireEvent.click(screen.getByRole('button', { name: 'Download shown users as CSV' }));
  fireEvent.click(screen.getByRole('button', { name: 'Download models as CSV' }));
  const files = await Promise.all(
    vi.mocked(saveFile).mock.calls.map(async ([blob, name]) => [name, await blob.text()]),
  );
  expect(files).toEqual([
    [
      'usage-users-2026-09-03-to-2026-09-10.csv',
      [
        'User,Account status,Turns,Tokens,Input tokens,Output tokens,Share of selection (%),Estimated cost of provided models (USD) over the whole UTC days 2026-09-03 to 2026-09-10',
        '01JF8Z6Q3V0R5K7N2M4P6T8W9Y,Active,200,8200000,8000000,200000,41,21.400000',
        'a-very-long-account-identifier-for-a-visiting-researcher,Suspended,140,5740000,5600000,140000,29,12.915250',
        '01JF8Z6Q3V0R5K7N2M4P6T8WAB,Access withdrawn,80,3280000,3200000,80000,16,0.004000',
        'Other · 21 users,,30,1230000,1200000,30000,6,',
        '',
      ].join('\r\n'),
    ],
    [
      'usage-models-2026-09-03-to-2026-09-10.csv',
      [
        'Model,Turns,Tokens,Input tokens,Output tokens,Share of selection (%),Estimated cost of provided models (USD) over the whole UTC days 2026-09-03 to 2026-09-10',
        'claude-sonnet-4-5-20250929,200,8200000,8000000,200000,41,48.315250',
        'anthropic/claude-opus-4-1-thinking,140,5740000,5600000,140000,29,',
        '',
      ].join('\r\n'),
    ],
  ]);
});
