// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as admin from '@/lib/api/accountAdmin';
import type { MailEntry } from '@/lib/api/accountAdmin';
import AccountMailPage from './page';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({ setup: { required: false, groups: [] } }),
}));
vi.mock('@/lib/api/accountAdmin', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/accountAdmin')>()),
  listMail: vi.fn(),
  previewMail: vi.fn(),
  createMail: vi.fn(),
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

async function previewToOne(when = '') {
  vi.mocked(admin.previewMail).mockResolvedValue({
    recipient_count: 1,
    subject: 'Upgrade',
    html: '<p>Hi</p>',
    text: 'Hi',
  });
  render(<AccountMailPage />);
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
    expect(within(one).getByText(/^scheduled · 1 recipient · /)).toBeInTheDocument();
    const many = screen.getByText('Survey').closest('li')!;
    expect(within(many).getByText(/^sent · 3 recipients · /)).toBeInTheDocument();
    fireEvent.click(within(one).getByRole('button', { name: 'Cancel' }));
    expect(
      within(one).getByText('Cancel this message to 1 account? It will not be sent.'),
    ).toBeInTheDocument();
  });

  it('previews, confirms and queues a message to one account in the singular', async () => {
    vi.mocked(admin.createMail).mockResolvedValue(entry({ status: 'sending', scheduled_at: null }));
    await previewToOne();
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(screen.getByText('Send this message to 1 account now?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm send' }));
    expect(await screen.findByText('Queued for 1 account.')).toBeInTheDocument();
  });

  it('asks to schedule a message to one account in the singular', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 11, 1, 10, 0, 0));
    await previewToOne('2026-12-01T11:00');
    fireEvent.click(screen.getByRole('button', { name: 'Schedule' }));
    expect(screen.getByText(/^Schedule this message to 1 account for .+\?$/)).toBeInTheDocument();
  });
});
