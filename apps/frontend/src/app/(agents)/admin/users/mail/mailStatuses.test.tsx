// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as admin from '@/lib/api/accountAdmin';
import type { MailEntry, MailRecipient } from '@/lib/api/accountAdmin';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import AccountMailPage from './page';

// The list of messages says each message's status, and each recipient's, in
// the page's language: a label, never the code the service keeps, capitalised
// in English like the page's other labels.

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/accountAdmin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accountAdmin')>()),
  listMail: vi.fn(),
  mailDetail: vi.fn(),
}));

const AT = '2026-12-10T12:00:00Z';

function entry(status: MailEntry['status'], scheduledAt: string | null = null): MailEntry {
  return {
    id: `mail-${status}`,
    subject: `About ${status}`,
    status,
    recipient_count: 3,
    scheduled_at: scheduledAt,
    sent_at: null,
    created_by: 'admin',
    created_at: AT,
    template_key: null,
    target_statuses: ['active'],
    target_admissions: ['approved'],
  };
}

function recipient(n: number, status: MailRecipient['status'], error: string | null = null) {
  return { account_id: `a${n}`, email: `person${n}@example.test`, status, error, sent_at: null };
}

const MESSAGES = [
  entry('scheduled', '2027-01-01T09:00:00Z'),
  entry('sending'),
  entry('sent'),
  entry('failed'),
  entry('cancelled', '2027-01-02T09:00:00Z'),
];

/** The list item of the message about `status`. */
function message(status: string): HTMLElement {
  return screen.getByText(`About ${status}`).closest('li')!;
}

function showRecipients(status: string, button: string) {
  fireEvent.click(within(message(status)).getByRole('button', { name: button }));
}

function inChinese() {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  render(
    <LocaleProvider>
      <AccountMailPage />
    </LocaleProvider>,
  );
}

beforeAll(async () => {
  // Chinese loads on demand, and these tests read it synchronously.
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.mocked(admin.listMail).mockResolvedValue({ broadcasts: MESSAGES, total: MESSAGES.length });
  vi.mocked(admin.mailDetail).mockResolvedValue({
    broadcast: MESSAGES[2],
    recipients: [
      recipient(1, 'sent'),
      recipient(2, 'failed', 'mailbox full'),
      recipient(3, 'skipped'),
      recipient(4, 'pending'),
    ],
    total_recipients: 4,
  });
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.resetAllMocks();
});

describe('the list of messages, in Chinese', () => {
  it('names each message’s status, and offers to cancel only the scheduled one', async () => {
    inChinese();
    expect(await screen.findByText(/^已安排 · 3 个收件人 · 定于 /)).toBeInTheDocument();
    for (const [status, label] of [
      ['sending', '发送中'],
      ['sent', '已发送'],
      ['failed', '发送失败'],
      ['cancelled', '已取消'],
    ]) {
      expect(
        within(message(status)).getByText(new RegExp(`^${label} · 3 个收件人 · `)),
      ).toBeInTheDocument();
    }
    expect(screen.getAllByRole('button', { name: '取消' })).toHaveLength(1);
    expect(within(message('scheduled')).getByRole('button', { name: '取消' })).toBeVisible();
  });

  it('names each recipient’s status', async () => {
    inChinese();
    await screen.findByText('About sent');
    showRecipients('sent', '收件人');
    expect(await screen.findByText('person1@example.test · 已发送')).toBeInTheDocument();
    expect(screen.getByText('person2@example.test · 发送失败 (mailbox full)')).toBeInTheDocument();
    expect(screen.getByText('person3@example.test · 已跳过')).toBeInTheDocument();
    expect(screen.getByText('person4@example.test · 待发送')).toBeInTheDocument();
  });
});

describe('the list of messages, in English', () => {
  it('names each status as a capitalised word', async () => {
    render(<AccountMailPage />);
    expect(await screen.findByText(/^Scheduled · 3 recipients · for /)).toBeInTheDocument();
    for (const [status, label] of [
      ['sending', 'Sending'],
      ['sent', 'Sent'],
      ['failed', 'Failed'],
      ['cancelled', 'Cancelled'],
    ]) {
      expect(
        within(message(status)).getByText(new RegExp(`^${label} · 3 recipients · `)),
      ).toBeVisible();
    }
    showRecipients('sent', 'Recipients');
    expect(await screen.findByText('person1@example.test · Sent')).toBeVisible();
    expect(screen.getByText('person2@example.test · Failed (mailbox full)')).toBeVisible();
    expect(screen.getByText('person3@example.test · Skipped')).toBeInTheDocument();
    expect(screen.getByText('person4@example.test · Pending')).toBeInTheDocument();
  });
});
