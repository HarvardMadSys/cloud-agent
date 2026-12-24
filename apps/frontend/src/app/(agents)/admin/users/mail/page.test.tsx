// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as admin from '@/lib/api/accountAdmin';
import type { MailEntry, MailPreview, MailRecipient } from '@/lib/api/accountAdmin';
import { loadDictionary } from '@/lib/i18n/translate';
import { setBrowserLocale } from '@/test/browserLocale';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { LanguageMenu } from '@/test/locale';
import { inTimeZone } from '@/test/timeZone';
import AccountMailPage from './page';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/accountAdmin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accountAdmin')>()),
  listMail: vi.fn(),
  mailDetail: vi.fn(),
  previewMail: vi.fn(),
  createMail: vi.fn(),
  cancelMail: vi.fn(),
}));

function entry(overrides: Partial<MailEntry> = {}): MailEntry {
  return {
    id: 'mail-1',
    subject: 'Upgrade',
    status: 'scheduled',
    recipient_count: 1,
    scheduled_at: '2026-12-11T09:00:00Z',
    sent_at: null,
    created_by: 'admin',
    created_at: '2026-12-10T09:00:00Z',
    template_key: null,
    target_statuses: ['active'],
    target_admissions: ['approved'],
    ...overrides,
  };
}

async function previewToOne(when = '', page: ReactElement = <AccountMailPage />) {
  vi.mocked(admin.previewMail).mockResolvedValue({
    recipient_count: 1,
    subject: 'Upgrade',
    html: '<p>Hi</p>',
    text: 'Hi',
  });
  render(page);
  fireEvent.change(screen.getByLabelText('Subject'), { target: { value: 'Upgrade' } });
  fireEvent.change(screen.getByLabelText('Body (Markdown)'), { target: { value: 'Hi' } });
  fireEvent.change(screen.getByLabelText('Send at (leave empty to send now)'), {
    target: { value: when },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
  expect(
    await screen.findByText('1 recipient (verified addresses only) · Upgrade'),
  ).toBeInTheDocument();
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(admin.listMail).mockResolvedValue({ broadcasts: [], total: 0 });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('mail to one account', () => {
  it('lists a message to one recipient in the singular, and to more in the plural', async () => {
    vi.mocked(admin.listMail).mockResolvedValue({
      broadcasts: [
        entry(),
        entry({ id: 'mail-2', subject: 'Survey', status: 'sent', recipient_count: 3 }),
      ],
      total: 2,
    });
    render(<AccountMailPage />);
    const one = (await screen.findByText('Upgrade')).closest('li')!;
    expect(within(one).getByText(/^Scheduled · 1 recipient · /)).toBeInTheDocument();
    const many = screen.getByText('Survey').closest('li')!;
    expect(within(many).getByText(/^Sent · 3 recipients · /)).toBeInTheDocument();
    fireEvent.click(within(one).getByRole('button', { name: 'Cancel' }));
    expect(
      within(one).getByText('Cancel this message to 1 account? It will not be sent.'),
    ).toBeInTheDocument();
  });

  it('says that the messages are old when the next page of them cannot be read', async () => {
    vi.mocked(admin.listMail).mockResolvedValue({ broadcasts: [entry()], total: 60 });
    render(<AccountMailPage />);
    await screen.findByText('Upgrade');
    vi.mocked(admin.listMail).mockRejectedValue(new Error('Out of reach'));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(
      await screen.findByText('Out of reach. What follows is from the previous read.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Upgrade')).toBeInTheDocument();
  });

  it('previews, confirms and queues a message to one account in the singular', async () => {
    vi.mocked(admin.createMail).mockResolvedValue(entry({ status: 'sending', scheduled_at: null }));
    await previewToOne();
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(screen.getByText('Send this message to 1 account now?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Send to 1 account' }));
    expect(await screen.findByText('Queued for 1 account.')).toBeInTheDocument();
  });

  it('asks nothing for a press on Send while a preview is out', async () => {
    await previewToOne();
    const reading = held<MailPreview>();
    vi.mocked(admin.previewMail).mockReturnValueOnce(reading.promise);
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    const send = screen.getByRole('button', { name: 'Send' });
    press(send);
    expectWaiting(send);
    expect(screen.queryByText('Send this message to 1 account now?')).not.toBeInTheDocument();
    await reading.answer({ recipient_count: 1, subject: 'Upgrade', html: '<p>Hi</p>', text: 'Hi' });
    expectReady(send);
    fireEvent.click(send);
    expect(screen.getByText('Send this message to 1 account now?')).toBeInTheDocument();
  });

  it('asks to schedule a message to one account in the singular', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 11, 1, 10, 0, 0));
    await previewToOne('2026-12-01T11:00');
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/^Schedule this message to 1 account for .+\?$/)).toBeInTheDocument();
  });
});

describe('refreshing the messages', () => {
  const detail = (status: MailRecipient['status']) => ({
    broadcast: entry(),
    recipients: [
      { account_id: 'account-1', email: 'ada@example.edu', status, error: null, sent_at: null },
    ],
    total_recipients: 1,
  });
  const refresh = () => fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

  beforeEach(() => {
    vi.mocked(admin.listMail).mockResolvedValue({ broadcasts: [entry()], total: 1 });
  });

  it('reads the open recipients again', async () => {
    vi.mocked(admin.mailDetail).mockResolvedValue(detail('pending'));
    render(<AccountMailPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Recipients' }));
    expect(await screen.findByText('ada@example.edu · Pending')).toBeInTheDocument();

    vi.mocked(admin.mailDetail).mockResolvedValue(detail('sent'));
    refresh();
    expect(await screen.findByText('ada@example.edu · Sent')).toBeInTheDocument();
  });

  it('drops an error of the list once a read succeeds', async () => {
    vi.mocked(admin.listMail).mockRejectedValueOnce(new Error('The list failed.'));
    render(<AccountMailPage />);
    expect(await screen.findByText('The list failed.')).toBeInTheDocument();
    refresh();
    expect(await screen.findByText('Upgrade')).toBeInTheDocument();
    expect(screen.queryByText('The list failed.')).not.toBeInTheDocument();
  });

  it('drops the error of a cancel that failed', async () => {
    vi.mocked(admin.cancelMail).mockRejectedValueOnce(new Error('It was already sent.'));
    render(<AccountMailPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel message' }));
    expect(await screen.findByText('It was already sent.')).toBeInTheDocument();
    refresh();
    expect(screen.queryByText('It was already sent.')).not.toBeInTheDocument();
  });

  it('cancels a message once, however often its button is pressed', async () => {
    const request = held<{ ok: boolean }>();
    vi.mocked(admin.cancelMail).mockClear().mockReturnValue(request.promise);
    render(<AccountMailPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    press(await screen.findByRole('button', { name: 'Cancel message' }));
    expectWaiting(screen.getByRole('button', { name: 'Cancel message' }), admin.cancelMail);
    await request.answer({ ok: true });
    expect(screen.queryByRole('button', { name: 'Cancel message' })).not.toBeInTheDocument();
  });

  it('drops an error of the recipients once a read succeeds', async () => {
    vi.mocked(admin.mailDetail)
      .mockResolvedValue(detail('sent'))
      .mockRejectedValueOnce(new Error('The recipients failed.'));
    render(<AccountMailPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Recipients' }));
    expect(await screen.findByText('The recipients failed.')).toBeInTheDocument();
    refresh();
    expect(await screen.findByText('ada@example.edu · Sent')).toBeInTheDocument();
    expect(screen.queryByText('The recipients failed.')).not.toBeInTheDocument();
  });
});

describe("the mail page's times, in a browser set to Chinese", () => {
  // The page says local times, with the zone named; these tests view it from New York.
  inTimeZone('America/New_York');
  const NOON = '2026-12-10T12:00:00Z';
  const page = (
    <LocaleProvider>
      <LanguageMenu />
      <AccountMailPage />
    </LocaleProvider>
  );

  beforeAll(async () => {
    // Chinese loads on demand, and these tests read it synchronously.
    await loadDictionary('zh-CN');
  });
  beforeEach(() => setBrowserLocale('zh-CN'));
  afterEach(() => {
    vi.restoreAllMocks();
    // The language chosen in one test is remembered; each starts in English.
    window.localStorage.clear();
  });

  it('lists when each message goes out in the language chosen, not the browser’s', async () => {
    vi.mocked(admin.listMail).mockResolvedValue({
      broadcasts: [
        entry({ scheduled_at: NOON }),
        entry({
          id: 'mail-2',
          subject: 'Survey',
          status: 'sent',
          scheduled_at: null,
          created_at: NOON,
        }),
      ],
      total: 2,
    });
    render(page);
    const scheduled = (await screen.findByText('Upgrade')).closest('li')!;
    const sent = screen.getByText('Survey').closest('li')!;
    const hover = /^Dec 10, 2026, 7:00:00\sAM EST\nDec 10, 2026, 12:00:00\sPM UTC$/;
    expect(
      within(scheduled).getByText(/ · 1 recipient · for Dec 10, 2026, 7:00:00\sAM EST$/),
    ).toHaveAttribute('title', expect.stringMatching(hover));
    expect(
      within(sent).getByText(/ · 1 recipient · Dec 10, 2026, 7:00:00\sAM EST$/),
    ).toHaveAttribute('title', expect.stringMatching(hover));

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(
      within(scheduled).getByText(/ · 1 个收件人 · 定于 2026年12月10日 GMT-5 07:00:00$/),
    ).toHaveAttribute('title', expect.stringMatching(/\n2026年12月10日 UTC 12:00:00$/));
    expect(
      within(sent).getByText(/ · 1 个收件人 · 2026年12月10日 GMT-5 07:00:00$/),
    ).toBeInTheDocument();
  });

  it('asks to schedule a message for a time in the language chosen', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 11, 1, 10, 0, 0));
    await previewToOne('2026-12-01T11:00', page);
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(
      screen.getByText(/^Schedule this message to 1 account for Dec 1, 2026, 11:00:00\sAM EST\?$/),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    expect(
      screen.getByText('在 2026年12月1日 GMT-5 11:00:00 把这封邮件发给 1 个账号？'),
    ).toBeInTheDocument();
  });
});
