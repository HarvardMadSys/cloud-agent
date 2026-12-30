// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as admin from '@/lib/api/accountAdmin';
import type { MailEntry } from '@/lib/api/accountAdmin';
import { loadDictionary } from '@/lib/i18n/translate';
import { setBrowserLocale } from '@/test/browserLocale';
import { LanguageMenu } from '@/test/locale';
import { inTimeZone } from '@/test/timeZone';
import AnnouncementsPage from './page';

vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/accountAdmin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accountAdmin')>()),
  listMail: vi.fn(),
}));

// The list says local times, and these tests read it in New York.
inTimeZone('America/New_York');
const NOON = '2020-12-10T12:00:00Z';
const EVERYONE: MailEntry['target_admissions'] = [
  'approved',
  'pending',
  'not_applied',
  'rejected',
  'revoked',
];

function entry(overrides: Partial<MailEntry> = {}): MailEntry {
  return {
    id: 'mail-1',
    subject: 'Upgrade',
    status: 'scheduled',
    recipient_count: 1,
    scheduled_at: NOON,
    sent_at: null,
    sent_count: 0,
    failed_count: 0,
    skipped_count: 0,
    erased_count: 0,
    created_by: 'admin:lead',
    created_at: '2020-12-09T09:00:00Z',
    template_key: null,
    target_statuses: ['active'],
    target_admissions: ['approved'],
    ...overrides,
  };
}
const about = (status: MailEntry['status'], change: Partial<MailEntry> = {}) =>
  entry({ id: `mail-${status}`, subject: `About ${status}`, status, ...change });
const answer = (broadcasts: MailEntry[], total = broadcasts.length) =>
  vi.mocked(admin.listMail).mockResolvedValue({ broadcasts, total });
const rowOf = async (subject: string) => (await screen.findByText(subject)).closest('tr')!;
/** A row's cells by their headings; the state under the name is for a phone. */
const cell = (row: HTMLElement, at: number) => within(row).getAllByRole('cell')[at - 1];

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  setBrowserLocale('zh-CN');
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});

describe('the list of announcements', () => {
  it('says how many of a message failed, where any did', async () => {
    answer([
      about('sent', { sent_count: 119, failed_count: 2 }),
      about('sending', { sent_count: 4, failed_count: 0 }),
      about('failed', { sent_count: 0, failed_count: 0 }),
    ]);
    render(<AnnouncementsPage />);
    expect(cell(await rowOf('About sent'), 2)).toHaveTextContent(/^Sent ?2 not confirmed$/);
    expect(document.title).toMatch(/^Announcements · Users · Admin/);
    expect(cell(await rowOf('About sending'), 2)).toHaveTextContent(/^Sending$/);
    expect(cell(await rowOf('About failed'), 2)).toHaveTextContent(/^Not confirmed$/);
  });

  it('leads from each to its own page, and to a new one', async () => {
    answer([entry()]);
    render(<AnnouncementsPage />);
    expect(await screen.findByRole('link', { name: 'Upgrade' })).toHaveAttribute(
      'href',
      '/admin/users/announcements/mail-1',
    );
    expect(screen.getByRole('link', { name: 'New announcement' })).toHaveAttribute(
      'href',
      '/admin/users/announcements/new',
    );
    expect(screen.getByRole('link', { name: 'Announcements' })).toHaveAttribute(
      'aria-current',
      'page',
    );
  });

  it('says to whom each went, how many they were, and its state', async () => {
    answer([
      about('scheduled'),
      // Without a time it waits for the next pass. It can still be cancelled, so it is not Sending.
      entry({ id: 'mail-waiting', subject: 'About waiting', scheduled_at: null }),
      about('sending'),
      about('sent', {
        recipient_count: 3,
        target_admissions: ['pending', 'approved', 'rejected'],
        target_statuses: ['active', 'suspended'],
      }),
      about('failed', {
        target_admissions: EVERYONE,
        target_statuses: ['suspended'],
      }),
      about('cancelled'),
    ]);
    render(<AnnouncementsPage />);
    const said = async (subject: string) => {
      const row = await rowOf(subject);
      return [cell(row, 1).textContent, cell(row, 2).textContent];
    };
    expect(await said('About scheduled')).toEqual(['Approved users, 1', 'Scheduled']);
    expect(await said('About waiting')).toEqual(['Approved users, 1', 'Waiting to be sent']);
    expect(await said('About sending')).toEqual(['Approved users, 1', 'Sending']);
    expect(await said('About sent')).toEqual([
      'Approved, waiting, and declined users (active and suspended), 3',
      'Sent',
    ]);
    expect(await said('About failed')).toEqual(['Everyone (suspended), 1', 'Not confirmed']);
    expect(await said('About cancelled')).toEqual(['Approved users, 1', 'Cancelled']);
  });

  it.each<[string, MailEntry['target_admissions'], MailEntry['target_statuses']]>([
    ['Withdrawn users', ['revoked'], ['active']],
    ['Withdrawn users (active and suspended)', ['revoked'], ['active', 'suspended']],
    // Not "Suspended users": one who was waiting or declined does not get it.
    ['Suspended users who had access', ['revoked'], ['suspended']],
    ['Approved and withdrawn users', ['approved', 'revoked'], ['active']],
    ['Approved and withdrawn users (suspended)', ['approved', 'revoked'], ['suspended']],
    [
      'Approved and withdrawn users (active and suspended)',
      ['revoked', 'approved'],
      ['active', 'suspended'],
    ],
    ['Everyone', EVERYONE, ['active']],
    ['Everyone (suspended)', EVERYONE, ['suspended']],
    ['Everyone (active and suspended)', EVERYONE, ['active', 'suspended']],
  ])('says whom it reaches: %s', async (words, access, states) => {
    answer([entry({ subject: 'About it', target_admissions: access, target_statuses: states })]);
    render(<AnnouncementsPage />);
    expect(cell(await rowOf('About it'), 1)).toHaveTextContent(`${words}, 1`);
  });

  it('says when each went, goes or was written, with its zone and UTC on hover', async () => {
    answer([
      entry(),
      entry({ id: 'b', subject: 'Sent', sent_at: '2020-12-11T12:00:00Z' }),
      entry({ id: 'c', subject: 'Now', scheduled_at: null, created_at: NOON }),
    ]);
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AnnouncementsPage />
      </LocaleProvider>,
    );
    const hover = /^10 Dec 2020, 07:00:00 EST\n10 Dec 2020, 12:00:00 UTC$/;
    const first = await rowOf('Upgrade');
    expect(within(first).getByText('10 Dec 2020, 07:00')).toHaveAttribute(
      'title',
      expect.stringMatching(hover),
    );
    expect(within(await rowOf('Now')).getByText('10 Dec 2020, 07:00')).toBeInTheDocument();
    const sent = screen.getByRole('link', { name: 'Sent' }).closest('tr')!;
    expect(within(sent).getByText('11 Dec 2020, 07:00')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(await within(first).findByText('2020年12月10日 07:00')).toHaveAttribute(
      'title',
      expect.stringMatching(/\n2020年12月10日 12:00:00 UTC$/),
    );
    expect(cell(first, 1)).toHaveTextContent('已批准的用户，1 人');
    expect(cell(first, 2)).toHaveTextContent('已安排');
  });

  it('names the day of kept rows in Chinese too', async () => {
    answer([entry()]);
    render(
      <LocaleProvider>
        <LanguageMenu />
        <AnnouncementsPage />
      </LocaleProvider>,
    );
    await rowOf('Upgrade');
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 86_400_000);
    vi.mocked(admin.listMail).mockRejectedValueOnce(new Error('The list failed.'));
    fireEvent.click(await screen.findByRole('button', { name: '刷新' }));
    expect(
      await screen.findByText(/^无法刷新。当前显示 昨天 \d\d:\d\d 的内容。$/),
    ).toBeInTheDocument();
  });

  it('keeps the page of the list in the address', async () => {
    answer([entry()], 60);
    render(<AnnouncementsPage />);
    await rowOf('Upgrade');
    answer([entry({ id: 'old', subject: 'Survey' })], 60);
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Survey')).toBeInTheDocument();
    expect(admin.listMail).toHaveBeenLastCalledWith(50);
    expect(window.location.search).toBe('?offset=50');
    expect(screen.getByText('51–60 of 60')).toBeInTheDocument();
  });

  it('says why another page cannot be read, and leaves the way back', async () => {
    answer([entry()], 60);
    render(<AnnouncementsPage />);
    await rowOf('Upgrade');
    vi.mocked(admin.listMail).mockRejectedValue(new Error('Out of reach'));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Could not load announcements.')).toBeInTheDocument();
    expect(screen.getByText('Out of reach')).toBeInTheDocument();
    answer([entry()], 60);
    fireEvent.click(screen.getByRole('button', { name: 'Previous' }));
    expect(await screen.findByText('Upgrade')).toBeInTheDocument();
  });

  it('keeps the rows when Refresh fails, says so, and drops it once a read succeeds', async () => {
    answer([entry()]);
    render(<AnnouncementsPage />);
    await rowOf('Upgrade');
    vi.mocked(admin.listMail).mockRejectedValueOnce(new Error('The list failed.'));
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText(/^Could not refresh\. Showing /)).toBeInTheDocument();
    expect(screen.getByText('The list failed.')).toBeInTheDocument();
    expect(screen.getByText('Upgrade')).toBeInTheDocument();
    answer([entry({ status: 'sent', sent_at: NOON })]);
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(screen.queryByText('The list failed.')).not.toBeInTheDocument());
    expect(cell(await rowOf('Upgrade'), 2)).toHaveTextContent('Sent');
  });

  it('offers a first one where there is none', async () => {
    answer([]);
    render(<AnnouncementsPage />);
    expect(await screen.findByText('No announcements yet')).toBeInTheDocument();
    expect(screen.getAllByRole('link', { name: 'New announcement' })).toHaveLength(2);
  });
});
