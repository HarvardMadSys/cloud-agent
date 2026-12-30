// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import * as admin from '@/lib/api/accountAdmin';
import type { MailEntry, MailRecipient } from '@/lib/api/accountAdmin';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { expectWaiting, held, press } from '@/test/heldRequest';
import { inTimeZone } from '@/test/timeZone';
import AnnouncementPage from './page';

vi.mock('next/navigation', async (importOriginal) => ({
  ...(await importOriginal<typeof import('next/navigation')>()),
  useParams: () => ({ announcementId: 'mail-1' }),
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn() } }));
vi.mock('@/lib/api/adminConfiguration', () => ({
  getConfiguration: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/accountAdmin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accountAdmin')>()),
  mailDetail: vi.fn(),
  cancelMail: vi.fn(),
}));

inTimeZone('America/New_York');
const NOON = '2026-12-10T12:00:00Z';

function entry(overrides: Partial<MailEntry> = {}): MailEntry {
  return {
    id: 'mail-1',
    subject: 'Upgrade',
    status: 'scheduled',
    recipient_count: 4,
    scheduled_at: NOON,
    sent_at: null,
    created_by: 'admin:lead',
    created_at: '2026-12-09T12:00:00Z',
    template_key: null,
    target_statuses: ['active'],
    target_admissions: ['approved'],
    ...overrides,
  };
}
const person = (n: number, status: MailRecipient['status'], error: string | null = null) => ({
  account_id: `a${n}`,
  email: `person${n}@example.test`,
  status,
  error,
  sent_at: null,
});
const PEOPLE = [
  person(1, 'sent'),
  person(2, 'failed', 'mailbox full'),
  person(3, 'skipped'),
  person(4, 'pending'),
];
/** Has a name, and mail at another address by now than the one written to. */
const RENAMED = {
  id: 'a2',
  email: 'new2@example.test',
  status: 'active',
  identity: { label: 'new2@example.test', user_name: 'Ada Marsh', identity_verified: true },
} as AccountEntry;
const detail = (
  change: Partial<MailEntry> = {},
  recipients = PEOPLE,
  total = recipients.length,
) => ({
  broadcast: entry(change),
  recipients,
  total_recipients: total,
});
const rowOf = (email: string) => screen.getAllByText(email)[0].closest('tr')!;
const cancelButton = () => screen.findByRole('button', { name: 'Cancel sending' });
const refresh = () => fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
const agree = async () =>
  fireEvent.click(
    within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel sending' }),
  );

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(lookupAccounts).mockResolvedValue({ accounts: [RENAMED] });
  vi.mocked(admin.mailDetail).mockResolvedValue(detail());
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('one announcement', () => {
  it('says its state, its times with their zone, who gets it and who wrote it', async () => {
    render(<AnnouncementPage />);
    expect(await screen.findByRole('heading', { name: 'Upgrade' })).toBeInTheDocument();
    expect(document.title).toMatch(/^Announcement · Users · Admin/);
    expect(screen.getByText('Scheduled')).toBeInTheDocument();
    const facts = document.querySelector('dl')!;
    expect(facts).toHaveTextContent(/Goes outDec 10, 2026, 7:00:00\sAM EST/);
    expect(facts).toHaveTextContent('ToApproved users, 4');
    expect(facts).toHaveTextContent(/By.*lead/);
    expect(facts).toHaveTextContent(/WrittenDec 9, 2026, 7:00:00\sAM EST/);
  });

  it('names what became of it at each address, with the reason of a failure', async () => {
    vi.mocked(admin.mailDetail).mockResolvedValue(detail({ status: 'sent', sent_at: NOON }));
    render(<AnnouncementPage />);
    await screen.findByText('mailbox full');
    expect(rowOf('person1@example.test')).toHaveTextContent('Accepted');
    // By name, over the address that it went to.
    expect(await screen.findByText('Ada Marsh')).toBeInTheDocument();
    expect(rowOf('person2@example.test')).toHaveTextContent(/Ada Marsh.*Not confirmedmailbox full/);
    expect(rowOf('person3@example.test')).toHaveTextContent('Skipped');
    expect(rowOf('person4@example.test')).toHaveTextContent('Waiting');
    // It has gone: nothing is left to cancel.
    expect(screen.queryByRole('button', { name: 'Cancel sending' })).not.toBeInTheDocument();
  });

  it('has a second line at every person before the names are read, and after', async () => {
    const names = held<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValue(names.promise);
    vi.mocked(admin.mailDetail).mockResolvedValue(
      detail({}, [person(5, 'sent'), person(6, 'sent'), person(7, 'sent')]),
    );
    render(<AnnouncementPage />);
    await screen.findAllByText('person5@example.test');
    const line = (email: string) => rowOf(email).querySelector('th > :last-child')!.textContent;
    expect([line('person5@example.test'), line('person6@example.test')]).toEqual([
      '\u00a0',
      '\u00a0',
    ]);
    const named = { ...RENAMED, id: 'a5' };
    const { user_name: _none, ...identity } = RENAMED.identity!;
    const unnamed = {
      ...RENAMED,
      id: 'a6',
      email: 'person6@example.test',
      identity: { ...identity, label: 'person6@example.test' },
    } as AccountEntry;
    await names.answer({ accounts: [named, unnamed] });
    expect(line('person5@example.test')).toBe('person5@example.test');
    expect(line('person6@example.test')).toBe('Unnamed user');
    expect(line('person7@example.test')).toBe('No such user');
  });

  it('says of a cancelled one that nobody waits for it', async () => {
    vi.mocked(admin.mailDetail).mockResolvedValue(
      detail({ status: 'cancelled' }, [person(4, 'pending')]),
    );
    render(<AnnouncementPage />);
    expect(await screen.findByText('Cancelled')).toBeInTheDocument();
    expect(rowOf('person4@example.test')).toHaveTextContent('Skipped');
    expect(screen.getByText('Was due')).toBeInTheDocument();
  });

  it('reads the next people and keeps the message meanwhile', async () => {
    vi.mocked(admin.mailDetail).mockResolvedValue(detail({}, PEOPLE, 104));
    render(<AnnouncementPage />);
    await screen.findByText('1–100 of 104');
    const next = held<ReturnType<typeof detail>>();
    vi.mocked(admin.mailDetail).mockReturnValue(next.promise);
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(screen.getByRole('heading', { name: 'Upgrade' })).toBeInTheDocument();
    await next.answer(detail({}, [person(101, 'sent')], 104));
    expect(rowOf('person101@example.test')).toBeInTheDocument();
    expect(admin.mailDetail).toHaveBeenLastCalledWith('mail-1', 100, expect.anything());
  });

  it('keeps what it shows when Refresh fails, and drops the error once a read succeeds', async () => {
    render(<AnnouncementPage />);
    await cancelButton();
    vi.mocked(admin.mailDetail).mockRejectedValueOnce(new Error('Out of reach'));
    refresh();
    expect(
      await screen.findByText('Out of reach. What follows is from the previous read.'),
    ).toBeInTheDocument();
    expect(rowOf('person1@example.test')).toBeInTheDocument();
    vi.mocked(admin.mailDetail).mockResolvedValue(detail({ status: 'sending' }));
    refresh();
    expect(await screen.findByText('Sending')).toBeInTheDocument();
    expect(screen.queryByText(/Out of reach/)).not.toBeInTheDocument();
  });

  it('says so where there is no such message', async () => {
    vi.mocked(admin.mailDetail).mockRejectedValue(
      new APIError('not_found', 'No such message.', 404),
    );
    render(<AnnouncementPage />);
    expect(
      await screen.findByText('There is no announcement with this address.'),
    ).toBeInTheDocument();
  });

  it('is in the administrator’s language', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    vi.mocked(admin.mailDetail).mockResolvedValue(detail({ status: 'sent', sent_at: NOON }));
    render(
      <LocaleProvider>
        <AnnouncementPage />
      </LocaleProvider>,
    );
    await screen.findByText('mailbox full');
    expect(rowOf('person1@example.test')).toHaveTextContent('已接受');
    expect(rowOf('person2@example.test')).toHaveTextContent('未确认');
    expect(rowOf('person3@example.test')).toHaveTextContent('已跳过');
    expect(rowOf('person4@example.test')).toHaveTextContent('待发送');
    expect(document.querySelector('dl')).toHaveTextContent('已批准的用户，4 人');
  });
});

describe('cancelling', () => {
  it('asks first, says how many will not get it, and cancels nothing on Keep it', async () => {
    render(<AnnouncementPage />);
    fireEvent.click(await cancelButton());
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/It will not go to 4 people\./)).toBeInTheDocument();
    const keep = within(dialog).getByRole('button', { name: 'Keep it' });
    expect(keep).toHaveFocus();
    fireEvent.click(keep);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(admin.cancelMail).not.toHaveBeenCalled();
  });

  it('says one person in the singular', async () => {
    vi.mocked(admin.mailDetail).mockResolvedValue(detail({ recipient_count: 1 }));
    render(<AnnouncementPage />);
    fireEvent.click(await cancelButton());
    expect(await screen.findByText(/It will not go to 1 person\./)).toBeInTheDocument();
  });

  it('sends one request, however often it is pressed, and shows the message as it is then', async () => {
    const request = held<{ ok: boolean }>();
    vi.mocked(admin.cancelMail).mockReturnValue(request.promise);
    render(<AnnouncementPage />);
    press(await cancelButton());
    await agree();
    await waitFor(() => expect(admin.cancelMail).toHaveBeenCalledOnce());
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    const button = await cancelButton();
    button.focus();
    expectWaiting(button, admin.cancelMail);
    vi.mocked(admin.mailDetail).mockResolvedValue(detail({ status: 'cancelled' }));
    await request.answer({ ok: true });
    expect(await screen.findByText('Cancelled')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Cancel sending' })).not.toBeInTheDocument();
  });

  it('says that it was too late, and shows that it has gone', async () => {
    vi.mocked(admin.cancelMail).mockRejectedValue(
      new APIError('not_cancellable', 'A sent message cannot be cancelled.', 409),
    );
    render(<AnnouncementPage />);
    fireEvent.click(await cancelButton());
    vi.mocked(admin.mailDetail).mockResolvedValue(detail({ status: 'sent', sent_at: NOON }));
    await agree();
    expect(await screen.findByText('A sent message cannot be cancelled.')).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Cancel sending' })).not.toBeInTheDocument(),
    );
    refresh();
    expect(screen.queryByText('A sent message cannot be cancelled.')).not.toBeInTheDocument();
  });
});

describe('what became of a message', () => {
  const outcome = async () =>
    (await screen.findByText('Accepted by the mail server')).closest('div')!;
  const shown = (change: Partial<MailEntry>, text = {}) => {
    vi.mocked(admin.mailDetail).mockResolvedValue({ ...detail(change), ...text });
    render(<AnnouncementPage />);
  };

  it('is how many the mail server accepted and how many it did not confirm, beside its text', async () => {
    shown(
      { status: 'sent', sent_at: NOON, recipient_count: 121, sent_count: 119, failed_count: 2 },
      { html: '<p>Hi</p>', text: 'Hi' },
    );
    expect(await outcome()).toHaveTextContent('119 of 121');
    // There, and over the people.
    expect(screen.getAllByText('2 not confirmed')).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: 'About Accepted by the mail server' }));
    expect(await screen.findByText(/so it may have arrived\.$/)).toBeInTheDocument();
    const mail = screen.getByTitle('Message preview');
    expect(mail).toHaveAttribute('srcdoc', '<p>Hi</p>');
    // The text of a mail runs nothing and opens nothing here.
    expect(mail).toHaveAttribute('sandbox', '');
  });

  it('accounts for everybody it was written to', async () => {
    const counts = { recipient_count: 20, sent_count: 9, failed_count: 1, skipped_count: 3 };
    shown({ status: 'sending', ...counts, erased_count: 2 });
    expect(await outcome()).toHaveTextContent(
      /9 of 20 ?1 not confirmed ?3 skipped, the address is no longer in use ?2 erased since, outcome not kept ?5 waiting/,
    );
  });

  it.each<[MailEntry['status'], string]>([
    ['scheduled', 'Not yet'],
    ['cancelled', 'Never'],
  ])('is not a number for one that is %s', async (status, words) => {
    shown({ status, sent_count: 0, failed_count: 0 });
    expect(await outcome()).toHaveTextContent(words);
  });

  it('is said to be unread where the server leaves it out', async () => {
    shown({ status: 'sent', sent_at: NOON });
    expect(await outcome()).toHaveTextContent('Could not be read');
    expect(screen.getAllByText('Could not be read')).toHaveLength(2);
    expect(screen.queryByTitle('Message preview')).not.toBeInTheDocument();
  });
});
