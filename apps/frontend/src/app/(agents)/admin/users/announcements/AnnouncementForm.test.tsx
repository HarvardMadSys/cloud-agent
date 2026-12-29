// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import toast from 'react-hot-toast';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as admin from '@/lib/api/accountAdmin';
import type { MailEntry, MailPreview } from '@/lib/api/accountAdmin';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { expectReady, expectWaiting, held, press } from '@/test/heldRequest';
import { LanguageMenu } from '@/test/locale';
import { openAbout } from '../../aboutTestFixtures';
import { AnnouncementForm } from './AnnouncementForm';

// An announcement goes to real people, so these tests are about what must hold before one leaves:
// it is the message that was shown, to a number that was counted and agreed to, once.

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn() } }));
vi.mock('@/lib/api/accountAdmin', () => ({
  previewMail: vi.fn(),
  testMail: vi.fn(),
  createMail: vi.fn(),
}));

const answer = (count: number, change: Partial<MailPreview> = {}): MailPreview => ({
  recipient_count: count,
  subject: 'Upgrade',
  html: '<p>Hi</p>',
  text: 'Hi',
  ...change,
});
const queued = (count: number) => ({ recipient_count: count }) as MailEntry;
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const choose = (name: string) => fireEvent.click(screen.getByRole('radio', { name }));
const tick = (name: string) => fireEvent.click(screen.getByRole('checkbox', { name }));
const question = () => screen.findByRole('dialog');
const inDialog = (name: string) =>
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name }));

/** A message of one's own, once the page has counted who it reaches. */
async function write({ count = 4, at = '', switchable = false } = {}) {
  vi.mocked(admin.previewMail).mockResolvedValue(answer(count));
  const sent = vi.fn();
  const form = <AnnouncementForm onSent={sent} />;
  render(
    switchable ? (
      <LocaleProvider>
        <LanguageMenu />
        {form}
      </LocaleProvider>
    ) : (
      form
    ),
  );
  choose('Empty');
  type('Subject', 'Upgrade');
  type('Text', '**Hi**');
  if (at) {
    choose('At a time');
    type('Date and time', at);
  }
  const people = count === 1 ? '1 person' : `${count} people`;
  const name = `${at ? 'Schedule for' : 'Send to'} ${people}`;
  await waitFor(() => expectReady(button(name)));
  return { sent, name };
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  // The form opens on a ready-made message, which is previewed too.
  vi.mocked(admin.previewMail).mockResolvedValue(answer(4));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  localStorage.clear();
});

describe('sending', () => {
  it('sends the message shown to the people chosen, once their number is agreed to', async () => {
    vi.mocked(admin.createMail).mockResolvedValue(queued(5));
    const { sent } = await write();
    tick('Waiting');
    vi.mocked(admin.previewMail).mockResolvedValue(answer(5));
    await waitFor(() => expectReady(button('Send to 5 people')));
    fireEvent.click(button('Send to 5 people'));
    const dialog = await question();
    expect(within(dialog).getByText('Send this message to 5 people now?')).toBeInTheDocument();
    expect(within(dialog).getByText('Upgrade')).toBeInTheDocument();
    // Enter on a question that has just opened sends nothing.
    expect(within(dialog).getByRole('button', { name: 'Back' })).toHaveFocus();
    expect(admin.createMail).not.toHaveBeenCalled();
    inDialog('Send to 5 people');
    await waitFor(() => expect(sent).toHaveBeenCalledOnce());
    expect(admin.createMail).toHaveBeenCalledWith(
      {
        template_key: null,
        template_vars: {},
        subject: 'Upgrade',
        body_markdown: '**Hi**',
        target_statuses: ['active'],
        target_admissions: ['approved', 'pending'],
      },
      null,
    );
    expect(toast.success).toHaveBeenCalledWith('Sending to 5 people');
  });

  it('sends nothing when the question is answered with Back', async () => {
    await write();
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Back');
    await waitFor(() => expectReady(button('Send to 4 people')));
    expect(admin.createMail).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Subject')).toHaveValue('Upgrade');
  });

  it('counts the people once more at Send, and asks with that number', async () => {
    await write();
    vi.mocked(admin.previewMail).mockResolvedValue(answer(6));
    fireEvent.click(button('Send to 4 people'));
    expect(
      within(await question()).getByText('Send this message to 6 people now?'),
    ).toBeInTheDocument();
  });

  it('is said in the singular to one person', async () => {
    vi.mocked(admin.createMail).mockResolvedValue(queued(1));
    await write({ count: 1 });
    fireEvent.click(button('Send to 1 person'));
    expect(
      within(await question()).getByText('Send this message to 1 person now?'),
    ).toBeInTheDocument();
    inDialog('Send to 1 person');
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('Sending to 1 person'));
  });

  it('sends once, however often its buttons are pressed, and stays held until the page has gone', async () => {
    const request = held<MailEntry>();
    vi.mocked(admin.createMail).mockReturnValue(request.promise);
    const { sent } = await write();
    const send = button('Send to 4 people');
    press(send);
    fireEvent.click(send);
    await question();
    const yes = within(screen.getByRole('dialog')).getByRole('button', {
      name: 'Send to 4 people',
    });
    fireEvent.click(yes);
    fireEvent.click(yes);
    await waitFor(() => expect(admin.createMail).toHaveBeenCalledOnce());
    // What is on its way is not what an edit made now would show.
    expect(screen.getByLabelText('Subject')).toBeDisabled();
    expect(screen.getByLabelText('Text')).toBeDisabled();
    for (const box of screen.getAllByRole('checkbox')) expect(box).toBeDisabled();
    await request.answer(queued(4));
    expect(sent).toHaveBeenCalledOnce();
    // The message is made: a press before the next page is here must not make a second one.
    fireEvent.click(button('Send to 4 people'));
    expect(button('Send to 4 people')).toHaveAttribute('aria-disabled', 'true');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(admin.createMail).toHaveBeenCalledOnce();
  });

  it('keeps a refused message, says why, and asks again before it is sent again', async () => {
    vi.mocked(admin.createMail).mockRejectedValue(
      new APIError('undeliverable_message', 'The notice template takes 800 bytes.', 422),
    );
    const { sent } = await write();
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Send to 4 people');
    expect(await screen.findByText('The notice template takes 800 bytes.')).toBeInTheDocument();
    expect(screen.queryByText(/may have been accepted/)).not.toBeInTheDocument();
    expect(sent).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Subject')).toHaveValue('Upgrade');
    fireEvent.click(button('Send to 4 people'));
    await question();
    expect(admin.createMail).toHaveBeenCalledOnce();
  });

  it.each([
    ['no answer came', new APIError('NETWORK_ERROR', 'Failed to fetch')],
    ['the server failed', new APIError('SERVER_ERROR', 'HTTP 500: ', 500)],
  ])('points to the list when %s, since it may have gone', async (_, cause) => {
    vi.mocked(admin.createMail).mockRejectedValue(cause);
    await write();
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Send to 4 people');
    const doubt = await screen.findByText(/may have been accepted all the same/);
    expect(within(doubt).getByRole('link', { name: 'Announcements' })).toHaveAttribute(
      'href',
      '/admin/users/announcements',
    );
  });
});

describe('before anything can be sent', () => {
  it('waits for a preview of exactly this message and these people', async () => {
    await write();
    const next = held<MailPreview>();
    vi.mocked(admin.previewMail).mockClear().mockReturnValue(next.promise);
    tick('Waiting');
    // The last number was for other people, so it is not said for these.
    const send = button('Send');
    press(send);
    expectWaiting(send);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() => expect(admin.previewMail).toHaveBeenCalledOnce());
    expect(admin.previewMail).toHaveBeenCalledWith(
      expect.objectContaining({ target_admissions: ['approved', 'pending'] }),
    );
    await next.answer(answer(9));
    expectReady(button('Send to 9 people'));
  });

  it('takes no answer about an earlier text for the one on screen', async () => {
    await write();
    const early = held<MailPreview>();
    vi.mocked(admin.previewMail).mockClear().mockReturnValue(early.promise);
    type('Text', 'Early');
    await waitFor(() => expect(admin.previewMail).toHaveBeenCalledOnce());
    const late = held<MailPreview>();
    vi.mocked(admin.previewMail).mockReturnValue(late.promise);
    type('Text', 'Late');
    await early.answer(answer(4));
    expect(button('Send to 4 people')).toHaveAttribute('aria-disabled', 'true');
    await waitFor(() => expect(admin.previewMail).toHaveBeenCalledTimes(2));
    await late.answer(answer(4));
    expectReady(button('Send to 4 people'));
  });

  it('keeps the last mail in view while the next one is drawn, apart from this page', async () => {
    await write();
    const frame = screen.getByTitle('Message preview');
    expect(frame).toHaveAttribute('sandbox', '');
    expect(frame).toHaveAttribute('srcdoc', '<p>Hi</p>');
    vi.mocked(admin.previewMail).mockReturnValue(held<MailPreview>().promise);
    type('Text', 'More');
    expect(screen.getByTitle('Message preview')).toHaveAttribute('srcdoc', '<p>Hi</p>');
  });

  it('sends no ready-made message with a gap in it, and shows where the gap is', async () => {
    vi.mocked(admin.previewMail).mockResolvedValue(answer(4));
    render(<AnnouncementForm onSent={vi.fn()} />);
    await waitFor(() => expect(admin.previewMail).toHaveBeenCalled());
    expect(admin.previewMail).toHaveBeenLastCalledWith(
      expect.objectContaining({
        template_key: 'maintenance',
        template_vars: { date: '…', duration: '…' },
      }),
    );
    expect(await screen.findByRole('button', { name: 'Send to 4 people' })).toBeDisabled();
    expect(button('Send me a test')).toBeDisabled();
    type('Starts', '3 January');
    expect(button('Send to 4 people')).toBeDisabled();
    type('Lasts', 'two hours');
    await waitFor(() => expectReady(button('Send to 4 people')));
    expect(admin.previewMail).toHaveBeenLastCalledWith(
      expect.objectContaining({ template_vars: { date: '3 January', duration: 'two hours' } }),
    );
  });

  it('keeps both of two fields that change at once, as when a browser fills them', async () => {
    render(<AnnouncementForm onSent={vi.fn()} />);
    act(() => {
      type('Starts', '3 January');
      type('Lasts', 'two hours');
    });
    expect(screen.getByLabelText('Starts')).toHaveValue('3 January');
    expect(screen.getByLabelText('Lasts')).toHaveValue('two hours');
    await waitFor(() => expectReady(button('Send to 4 people')));
  });

  it('keeps what was typed under each start, and sends only what the chosen one uses', async () => {
    await write();
    choose('New feature');
    type('Feature', 'Goals');
    type('What it does', 'Works on');
    await waitFor(() =>
      expect(admin.previewMail).toHaveBeenLastCalledWith(
        expect.objectContaining({
          template_key: 'announcement',
          template_vars: { feature_name: 'Goals', description: 'Works on' },
          subject: '',
          body_markdown: '',
        }),
      ),
    );
    choose('Empty');
    expect(screen.getByLabelText('Subject')).toHaveValue('Upgrade');
  });

  it('sends to nobody neither with no choice made nor with nobody in it', async () => {
    await write();
    tick('Approved');
    expect(button('Send')).toBeDisabled();
    expect(screen.getByText('Choose who gets it.')).toBeInTheDocument();
    vi.mocked(admin.previewMail).mockResolvedValue(answer(0));
    tick('Declined');
    expect(await screen.findByRole('button', { name: 'Send to 0 people' })).toBeDisabled();
  });

  it('says why the deployment cannot send it, and offers neither a send nor a test', async () => {
    await write();
    expectReady(button('Send me a test'));
    vi.mocked(admin.previewMail).mockResolvedValue(
      answer(4, { delivery_problem: 'Account mail is not configured.' }),
    );
    type('Text', 'x');
    expect(await screen.findByText('Account mail is not configured.')).toBeInTheDocument();
    expect(screen.getByTitle('Message preview')).toBeInTheDocument();
    expect(button('Send to 4 people')).toBeDisabled();
    expect(button('Send me a test')).toBeDisabled();
  });

  it('asks nothing when the last count finds a problem', async () => {
    await write();
    vi.mocked(admin.previewMail).mockResolvedValue(answer(4, { delivery_problem: 'No mail.' }));
    fireEvent.click(button('Send to 4 people'));
    expect(await screen.findByText('No mail.')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('says that a preview failed, sends nothing then, and tries again', async () => {
    await write();
    vi.mocked(admin.previewMail).mockRejectedValue(new APIError('invalid', 'Too long.', 422));
    type('Text', 'x');
    expect(await screen.findByText('Too long.')).toBeInTheDocument();
    expect(button('Send to 4 people')).toBeDisabled();
    vi.mocked(admin.previewMail).mockResolvedValue(answer(4));
    fireEvent.click(button('Retry'));
    await waitFor(() => expectReady(button('Send to 4 people')));
    expect(screen.queryByText('Too long.')).not.toBeInTheDocument();
  });

  it('says who never gets mail, and offers no closed accounts', async () => {
    await write();
    expect(openAbout('To')).toHaveTextContent('Only verified email addresses receive it.');
    expect(screen.getByRole('checkbox', { name: 'Suspended' })).toBeInTheDocument();
    expect(screen.queryByRole('checkbox', { name: 'Closed' })).not.toBeInTheDocument();
  });
});

describe('a test to oneself', () => {
  it('sends the message on screen, holds it meanwhile, and says that it went', async () => {
    const request = held<{ ok: boolean }>();
    vi.mocked(admin.testMail).mockReturnValue(request.promise);
    await write();
    press(button('Send me a test'));
    expectWaiting(button('Send me a test'), admin.testMail);
    expect(screen.getByLabelText('Subject')).toBeDisabled();
    expect(admin.testMail).toHaveBeenCalledWith(
      expect.objectContaining({ subject: 'Upgrade', body_markdown: '**Hi**' }),
    );
    await request.answer({ ok: true });
    expect(screen.getByText('A test was sent to your own verified address.')).toBeInTheDocument();
    expect(admin.createMail).not.toHaveBeenCalled();
    // It was about the text as it was.
    type('Text', 'x');
    expect(screen.queryByText(/A test was sent/)).not.toBeInTheDocument();
  });

  it('says why it could not go', async () => {
    vi.mocked(admin.testMail).mockRejectedValue(
      new APIError('no_address', 'Your account has no verified email address.', 400),
    );
    await write();
    fireEvent.click(button('Send me a test'));
    expect(
      await screen.findByText('Your account has no verified email address.'),
    ).toBeInTheDocument();
  });
});

describe('scheduling', () => {
  const PAST = /That time has passed/;
  const LATE = /later than the server can store/;

  it('never sends now because a time is still missing', async () => {
    await write();
    choose('At a time');
    expect(button('Schedule for 4 people')).toBeDisabled();
    type('Date and time', '2999-01-01T10:00');
    expectReady(button('Schedule for 4 people'));
  });

  it('asks with the time and its zone, and sends that time', async () => {
    vi.mocked(admin.createMail).mockResolvedValue(queued(2));
    const { name } = await write({ count: 2, at: '2999-01-01T10:00' });
    fireEvent.click(button(name));
    expect(
      within(await question()).getByText(
        /^Send this message to 2 people on Jan 1, 2999, 10:00:00\sAM .+\?$/,
      ),
    ).toBeInTheDocument();
    inDialog(name);
    await waitFor(() =>
      expect(admin.createMail).toHaveBeenCalledWith(
        expect.anything(),
        new Date('2999-01-01T10:00').toISOString(),
      ),
    );
    expect(toast.success).toHaveBeenCalledWith('Scheduled for 2 people');
  });

  it('sends now once Now is chosen again, whatever time was typed', async () => {
    vi.mocked(admin.createMail).mockResolvedValue(queued(4));
    await write({ at: '2999-01-01T10:00' });
    choose('Now');
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Send to 4 people');
    await waitFor(() => expect(admin.createMail).toHaveBeenCalledWith(expect.anything(), null));
  });

  it('checks the time again at the answer, as the server measures it then', async () => {
    // 50 s into 10:00, the current minute can still be scheduled.
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 11, 1, 10, 0, 50));
    const { name } = await write({ at: '2026-12-01T10:00' });
    fireEvent.click(button(name));
    await question();
    // Agreed to at 10:01:05, it is more than the server's minute of grace past.
    vi.setSystemTime(new Date(2026, 11, 1, 10, 1, 5));
    inDialog(name);
    expect(await screen.findByText(PAST)).toBeInTheDocument();
    expect(admin.createMail).not.toHaveBeenCalled();
  });

  it('says a time that the server finds past as it says one of its own', async () => {
    // This browser's clock may be behind the server's: the server has the last word.
    vi.mocked(admin.createMail).mockRejectedValue(
      new APIError('scheduled_in_past', 'Choose a time in the future.', 422),
    );
    const { name } = await write({ at: '2999-01-01T10:00' });
    fireEvent.click(button(name));
    await question();
    inDialog(name);
    expect(await screen.findByText(PAST)).toBeInTheDocument();
    expect(screen.queryByText(/may have been accepted/)).not.toBeInTheDocument();
  });

  it.each([
    ['past', '2020-01-01T10:00', PAST],
    ['too late', '9999-12-31T23:00', LATE],
    ['no time at all', '10000-01-01T00:00', LATE],
  ])('refuses a time that is %s without asking, until it changes', async (_, at, said) => {
    const { name } = await write({ at });
    const when = screen.getByLabelText('Date and time');
    // The picker offers nothing before the current minute, nor what the server cannot read.
    const earliest = new Date(when.getAttribute('min') ?? '').getTime();
    expect(Math.abs(earliest - Date.now())).toBeLessThan(2 * 60_000);
    expect(when).toHaveAttribute('max', '9999-12-30T00:00');
    fireEvent.click(button(name));
    expect(screen.getByText(said)).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    type('Date and time', '9999-12-30T00:00');
    expect(screen.queryByText(said)).not.toBeInTheDocument();
    fireEvent.click(button(name));
    expect(await question()).toBeInTheDocument();
    expect(admin.createMail).not.toHaveBeenCalled();
  });
});

describe('in Chinese', () => {
  it('names the people by the states of the list, and says a refusal again in the new language', async () => {
    const { name } = await write({ at: '2020-01-01T10:00', switchable: true });
    fireEvent.click(button(name));
    expect(screen.getByText(/That time has passed/)).toBeInTheDocument();
    fireEvent.click(button('简体中文'));
    expect(
      await screen.findByText('这个时间已经过去。请选择将来的时间，或立即发送。'),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('checkbox').map((box) => box.closest('label')?.textContent)).toEqual(
      ['已批准', '等待中', '未申请', '已拒绝', '已撤销', '正常', '已停用'],
    );
    act(() => type('日期和时间', '2999-01-01T10:00'));
    fireEvent.click(button('定时发送给 4 人'));
    expect(
      within(await question()).getByText(/^在 2999年1月1日 .+ 把这封邮件发给 4 人？$/),
    ).toBeVisible();
  });
});
