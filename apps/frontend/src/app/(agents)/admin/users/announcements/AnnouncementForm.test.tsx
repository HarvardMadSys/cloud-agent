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
import { fakePollTimers } from '@/test/pollTimers';
import { openAbout } from '../../aboutTestFixtures';
import { clearAccountDrafts } from '@/components/features/auth/accountDrafts';
import { keepAnnouncementDraft, readAnnouncementDraft } from '@/lib/announcementDraft';
import { AnnouncementForm } from './AnnouncementForm';

// An announcement goes to real people, so these tests are about what must hold before one leaves:
// it is the message that was shown, to a number that was counted and agreed to, once.

const account = vi.hoisted(() => ({ id: 'lead' }));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => account.id,
}));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/lib/api/accountAdmin', () => ({
  previewMail: vi.fn(),
  testMail: vi.fn(),
  createMail: vi.fn(),
  mailAudience: vi.fn(),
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
  // A preview is asked for a moment after the last change. `findBy…` and `waitFor` move this clock
  // rather than wait for it.
  fakePollTimers();
  vi.resetAllMocks();
  vi.mocked(admin.mailAudience).mockRejectedValue(
    new APIError('not_found', 'No such message.', 404),
  );
  // The form opens on a ready-made message, which is previewed too.
  vi.mocked(admin.previewMail).mockResolvedValue(answer(4));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  localStorage.clear();
  sessionStorage.clear();
  account.id = 'lead';
});

const PAST = /That time has passed/;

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
      // This server has not said that it takes keys.
      null,
      false,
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
    // The message is made: a press before the next page is here must not start a second one.
    const previews = vi.mocked(admin.previewMail).mock.calls.length;
    fireEvent.click(button('Send to 4 people'));
    await act(async () => {});
    expect(admin.previewMail).toHaveBeenCalledTimes(previews);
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
    expect(screen.queryByText(/may already have been sent/)).not.toBeInTheDocument();
    expect(sent).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Subject')).toHaveValue('Upgrade');
    fireEvent.click(button('Send to 4 people'));
    await question();
    expect(admin.createMail).toHaveBeenCalledOnce();
  });

  it('says that nobody is left at the last count, and keeps the focus in the form', async () => {
    await write();
    vi.mocked(admin.previewMail).mockResolvedValue(answer(0));
    button('Send to 4 people').focus();
    fireEvent.click(button('Send to 4 people'));
    expect(
      await screen.findByText('Nobody matches this choice any more, so nothing was sent.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('group', { name: 'Send' })).toHaveFocus();
    expect(admin.createMail).not.toHaveBeenCalled();
  });
});

describe('an attempt that ended without a clear answer', () => {
  const NO_ANSWER = new APIError('NETWORK_ERROR', 'Failed to fetch');
  const DOUBT = /^An earlier attempt may already have been sent\. Look/;
  async function attempt(cause: unknown) {
    vi.mocked(admin.createMail).mockRejectedValueOnce(cause);
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Send to 4 people');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => expectReady(button('Send to 4 people')));
  }
  /** Leaves the form and comes back to it. */
  async function comeBack() {
    cleanup();
    render(<AnnouncementForm onSent={vi.fn()} />);
    await act(async () => {});
  }

  it.each([
    ['no answer came', NO_ANSWER],
    ['the server failed', new APIError('SERVER_ERROR', 'HTTP 500: ', 500)],
  ])('points to the list when %s, since it may have gone', async (_, cause) => {
    await write();
    await attempt(cause);
    expect(
      within(screen.getByText(DOUBT)).getByRole('link', { name: 'Announcements' }),
    ).toHaveAttribute('href', '/admin/users/announcements');
  });

  it('keeps saying so through Back, a test, a failed count, an edit and a clear refusal', async () => {
    vi.mocked(admin.testMail).mockResolvedValue({ ok: true });
    await write();
    await attempt(NO_ANSWER);
    fireEvent.click(button('Send to 4 people'));
    // The question says it too, where the second one is agreed to.
    expect(
      within(await question()).getByText('An earlier attempt may already have been sent.'),
    ).toBeInTheDocument();
    inDialog('Back');
    await waitFor(() => expectReady(button('Send to 4 people')));
    expect(screen.getByText(DOUBT)).toBeInTheDocument();
    fireEvent.click(button('Send me a test'));
    expect(await screen.findByText(/A test was sent/)).toBeInTheDocument();
    expect(screen.getByText(DOUBT)).toBeInTheDocument();
    vi.mocked(admin.previewMail).mockRejectedValueOnce(new Error('No count'));
    fireEvent.click(button('Send to 4 people'));
    expect(await screen.findByText('No count')).toBeInTheDocument();
    expect(screen.getByText(DOUBT)).toBeInTheDocument();
    type('Text', 'Other');
    await waitFor(() => expectReady(button('Send to 4 people')));
    // This one is known not to have gone; the first is not.
    await attempt(new APIError('undeliverable_message', 'Too long.', 422));
    expect(screen.getByText(DOUBT)).toBeInTheDocument();
  });

  it('is not said of a send under way, nor after one that succeeds', async () => {
    const request = held<MailEntry>();
    vi.mocked(admin.createMail).mockReturnValue(request.promise);
    await write();
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Send to 4 people');
    await waitFor(() => expect(admin.createMail).toHaveBeenCalledOnce());
    expect(screen.queryByText(DOUBT)).not.toBeInTheDocument();
    await request.answer(queued(4));
    expect(screen.queryByText(DOUBT)).not.toBeInTheDocument();
    await comeBack();
    expect(screen.queryByText(DOUBT)).not.toBeInTheDocument();
    expect(screen.getByLabelText('Starts')).toHaveValue('');
  });

  it('is said on coming back when the form was left before the answer', async () => {
    const request = held<MailEntry>();
    vi.mocked(admin.createMail).mockReturnValue(request.promise);
    await write();
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Send to 4 people');
    await waitFor(() => expect(admin.createMail).toHaveBeenCalledOnce());
    await comeBack();
    expect(screen.getByText(DOUBT)).toBeInTheDocument();
    expect(screen.getByLabelText('Subject')).toHaveValue('Upgrade');
  });

  it('comes back with its draft, which is previewed and counted again before it can go', async () => {
    await write({ at: '2999-01-01T10:00' });
    vi.mocked(admin.createMail).mockRejectedValueOnce(NO_ANSWER);
    fireEvent.click(button('Schedule for 4 people'));
    await question();
    inDialog('Schedule for 4 people');
    await screen.findByText(DOUBT);
    const again = held<MailPreview>();
    vi.mocked(admin.previewMail).mockClear().mockReturnValue(again.promise);
    await comeBack();
    expect(screen.getByLabelText('Subject')).toHaveValue('Upgrade');
    expect(screen.getByLabelText('Text')).toHaveValue('**Hi**');
    expect(screen.getByLabelText('Date and time')).toHaveValue('2999-01-01T10:00');
    expect(screen.getByText(DOUBT)).toBeInTheDocument();
    press(button('Schedule'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(admin.previewMail).toHaveBeenLastCalledWith(
        expect.objectContaining({ subject: 'Upgrade', body_markdown: '**Hi**' }),
      ),
    );
    await again.answer(answer(7));
    await waitFor(() => expectReady(button('Schedule for 7 people')));
  });
});

describe('a server that takes a key for each message', () => {
  const KNOWS: Partial<MailPreview> = { takes_request_key: true };
  const NO_ANSWER = new APIError('NETWORK_ERROR', 'Failed to fetch');
  const SAFE = /^An earlier attempt may already have been sent\. If it was, sending it again does/;
  const UNSURE = /^An earlier attempt may already have been sent\. Look/;
  const keys = () => vi.mocked(admin.createMail).mock.calls.map(([, , key]) => key);

  async function begin() {
    const written = await write();
    vi.mocked(admin.previewMail).mockClear().mockResolvedValue(answer(4, KNOWS));
    type('Text', 'Known');
    await waitFor(() => expect(admin.previewMail).toHaveBeenCalledOnce());
    await waitFor(() => expectReady(button('Send to 4 people')));
    return written;
  }
  async function attempt(outcome: unknown) {
    const { calls } = vi.mocked(admin.createMail).mock;
    const before = calls.length;
    if (outcome instanceof Error) vi.mocked(admin.createMail).mockRejectedValueOnce(outcome);
    else vi.mocked(admin.createMail).mockResolvedValueOnce(outcome as MailEntry);
    fireEvent.click(button('Send to 4 people'));
    const said = (await question()).textContent;
    inDialog('Send to 4 people');
    await waitFor(() => expect(calls).toHaveLength(before + 1));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    return said;
  }
  const settled = () => waitFor(() => expectReady(button('Send to 4 people')));

  it('keeps the key through a retry, an edit and a return, and says that a retry is safe', async () => {
    await begin();
    await attempt(NO_ANSWER);
    expect(await screen.findByText(SAFE)).toBeInTheDocument();
    await settled();
    expect(await attempt(NO_ANSWER)).toContain('does not send it twice');
    await settled();
    type('Text', 'Edited');
    await settled();
    await attempt(NO_ANSWER);
    cleanup();
    render(<AnnouncementForm onSent={vi.fn()} />);
    await settled();
    expect(screen.getByText(SAFE)).toBeInTheDocument();
    await attempt(queued(4));
    expect(keys()).toEqual(Array(4).fill(expect.stringMatching(/^[A-Za-z0-9_-]{16,64}$/)));
    expect(new Set(keys()).size).toBe(1);
  });

  it('keeps the key of a request whose answer nobody waited for', async () => {
    await begin();
    vi.mocked(admin.createMail).mockReturnValueOnce(held<MailEntry>().promise);
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Send to 4 people');
    await waitFor(() => expect(admin.createMail).toHaveBeenCalledOnce());
    cleanup();
    render(<AnnouncementForm onSent={vi.fn()} />);
    await settled();
    expect(screen.getByText(SAFE)).toBeInTheDocument();
    await attempt(queued(4));
    expect(new Set(keys()).size).toBe(1);
  });

  it.each([
    ['sent', toast.success, /already sent this announcement\. Nothing was sent again/],
    ['failed', toast.error, /confirmed none of it\. Nothing was sent again/],
  ] as const)(
    'opens what an earlier attempt made and %s, and claims no new send',
    async (status, say, words) => {
      const { sent } = await begin();
      await attempt(NO_ANSWER);
      await settled();
      await attempt({ ...queued(4), id: 'mail-7', status });
      await waitFor(() => expect(sent).toHaveBeenCalledExactlyOnceWith('mail-7'));
      expect(say).toHaveBeenCalledExactlyOnceWith(expect.stringMatching(words));
    },
  );

  /** A scheduled send whose answer was lost, looked at again after its time. */
  async function scheduledBefore() {
    vi.setSystemTime(new Date(2026, 11, 1, 9, 0));
    vi.mocked(admin.previewMail).mockClear();
    const written = await write({ at: '2026-12-01T10:00' });
    vi.mocked(admin.previewMail).mockResolvedValue(answer(4, KNOWS));
    type('Text', 'Known');
    await waitFor(() => expectReady(button('Schedule for 4 people')));
    vi.mocked(admin.createMail).mockRejectedValueOnce(NO_ANSWER);
    fireEvent.click(button('Schedule for 4 people'));
    await question();
    inDialog('Schedule for 4 people');
    expect(await screen.findByText(SAFE)).toBeInTheDocument();
    await waitFor(() => expectReady(button('Schedule for 4 people')));
    vi.setSystemTime(new Date(2026, 11, 1, 11, 0));
    return written;
  }

  it('asks the server for a scheduled one whose time has passed, and makes none', async () => {
    const { sent } = await scheduledBefore();
    vi.mocked(admin.createMail).mockResolvedValueOnce({
      ...queued(4),
      id: 'mail-7',
      status: 'sent',
    });
    fireEvent.click(button('Schedule for 4 people'));
    await waitFor(() => expect(sent).toHaveBeenCalledExactlyOnceWith('mail-7'));
    const [first, second] = vi.mocked(admin.createMail).mock.calls;
    expect(second).toEqual([...first.slice(0, 3), true]);
  });

  it('says that its time has passed once the server knows no such message', async () => {
    const { sent } = await scheduledBefore();
    vi.mocked(admin.createMail).mockRejectedValueOnce(
      new APIError('not_created', 'No earlier request created this announcement.', 404),
    );
    fireEvent.click(button('Schedule for 4 people'));
    expect(await screen.findByText(PAST)).toBeInTheDocument();
    expect(screen.queryByText(SAFE)).not.toBeInTheDocument();
    expect(sent).not.toHaveBeenCalled();
  });

  it('takes another key for the next draft', async () => {
    await begin();
    await attempt(queued(4));
    cleanup();
    await begin();
    await attempt(queued(4));
    expect(new Set(keys()).size).toBe(2);
  });

  it('does not call a retry safe after an attempt without a key', async () => {
    await write();
    await attempt(NO_ANSWER);
    await settled();
    // The new release is here by now, and nothing ties the first attempt to a key.
    vi.mocked(admin.previewMail).mockResolvedValue(answer(4, KNOWS));
    expect(await attempt(NO_ANSWER)).not.toContain('twice');
    await settled();
    expect(screen.getByText(UNSURE)).toBeInTheDocument();
    expect(keys()).toEqual([null, expect.any(String)]);
  });

  it('does not call a retry safe, nor send the key, once the server no longer takes one', async () => {
    await begin();
    await attempt(NO_ANSWER);
    await settled();
    vi.mocked(admin.previewMail).mockResolvedValue(answer(4));
    expect(await attempt(NO_ANSWER)).not.toContain('twice');
    await settled();
    expect(screen.getByText(UNSURE)).toBeInTheDocument();
    expect(keys()).toEqual([expect.any(String), null]);
  });

  it('says that an earlier version went, and that another send is another email', async () => {
    await begin();
    await attempt(NO_ANSWER);
    await settled();
    type('Text', 'Edited');
    await settled();
    await attempt(new APIError('request_key_reused', 'Already accepted.', 409));
    expect(await screen.findByText(/so this one was not sent\.$/)).toBeInTheDocument();
    await settled();
    expect(await attempt(queued(4))).toContain('Sending this one is another email.');
    const [first, second, third] = keys();
    expect(second).toBe(first);
    expect(third).not.toBe(first);
  });

  it('does not call a message sent that was cancelled since the first attempt', async () => {
    const { sent } = await begin();
    await attempt(NO_ANSWER);
    await settled();
    await attempt({ ...queued(4), status: 'cancelled' });
    expect(await screen.findByText(/accepted and then cancelled/)).toBeInTheDocument();
    expect(sent).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
    await settled();
    await attempt(queued(4));
    expect(sent).toHaveBeenCalledOnce();
    expect(new Set(keys()).size).toBe(2);
  });

  it('takes a doubt that the release before kept for one without a key', async () => {
    await write();
    cleanup();
    const {
      key: _key,
      pending: _pending,
      ...before
    } = readAnnouncementDraft('lead') as Record<string, unknown>;
    keepAnnouncementDraft('lead', { ...before, doubt: true });
    vi.mocked(admin.previewMail).mockResolvedValue(answer(4, KNOWS));
    render(<AnnouncementForm onSent={vi.fn()} />);
    await settled();
    expect(screen.getByText(UNSURE)).toBeInTheDocument();
  });
});

describe('the people of each choice', () => {
  it('are counted within the account states chosen', async () => {
    vi.mocked(admin.mailAudience).mockResolvedValue({
      counts: [
        { status: 'active', admission: 'approved', count: 12 },
        { status: 'suspended', admission: 'approved', count: 3 },
        { status: 'active', admission: 'pending', count: 1 },
      ],
    });
    await write();
    const box = (name: string) => screen.getByRole('checkbox', { name });
    await waitFor(() => expect(box('Approved')).toHaveAccessibleDescription('12 people'));
    expect(box('Waiting')).toHaveAccessibleDescription('1 person');
    expect(box('Declined')).toHaveAccessibleDescription('0 people');
    tick('Suspended');
    expect(box('Approved')).toHaveAccessibleDescription('15 people');
  });

  it('are said to be unknown where they cannot be read, and the form works', async () => {
    await write();
    expect(await screen.findByText('The number of people could not be read.')).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Approved' })).not.toHaveAccessibleDescription();
  });
});

it('shows who the mail comes from, where the server says so', async () => {
  await write();
  expect(screen.queryByText('From')).not.toBeInTheDocument();
  vi.mocked(admin.previewMail).mockResolvedValue(
    answer(4, { sender: 'Example Lab <agent@example.edu>' }),
  );
  type('Text', 'Again');
  expect(await screen.findByText('Example Lab <agent@example.edu>')).toBeInTheDocument();
});

describe('the draft', () => {
  const comeBack = async () => {
    cleanup();
    render(<AnnouncementForm onSent={vi.fn()} />);
    await act(async () => {});
  };

  it('stays while the page is left, for its account alone', async () => {
    await write();
    account.id = 'other';
    await comeBack();
    expect(screen.getByLabelText('Starts')).toHaveValue('');
    account.id = 'lead';
    await comeBack();
    expect(screen.getByLabelText('Subject')).toHaveValue('Upgrade');
  });

  it('is gone once it is sent, or its account has signed out', async () => {
    vi.mocked(admin.createMail).mockResolvedValue(queued(4));
    const { sent } = await write();
    fireEvent.click(button('Send to 4 people'));
    await question();
    inDialog('Send to 4 people');
    await waitFor(() => expect(sent).toHaveBeenCalled());
    await comeBack();
    expect(screen.getByLabelText('Starts')).toHaveValue('');
    type('Starts', 'Monday');
    cleanup();
    clearAccountDrafts('lead');
    await comeBack();
    expect(screen.getByLabelText('Starts')).toHaveValue('');
  });

  it('is thrown away only once that is agreed to', async () => {
    await write();
    fireEvent.click(button('Discard draft'));
    await question();
    inDialog('Back');
    await act(async () => {});
    expect(screen.getByLabelText('Subject')).toHaveValue('Upgrade');
    fireEvent.click(button('Discard draft'));
    await question();
    inDialog('Discard draft');
    await waitFor(() => expect(screen.getByLabelText('Starts')).toHaveValue(''));
    expect(screen.queryByRole('button', { name: 'Discard draft' })).not.toBeInTheDocument();
  });

  it('that an earlier release kept in another shape is left alone', async () => {
    keepAnnouncementDraft('lead', { draft: { kind: 'custom' }, when: 3 });
    await comeBack();
    expect(screen.getByLabelText('Starts')).toHaveValue('');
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

  it('drops an answer that comes after a later one', async () => {
    await write();
    const early = held<MailPreview>();
    vi.mocked(admin.previewMail).mockClear().mockReturnValue(early.promise);
    type('Text', 'Early');
    await waitFor(() => expect(admin.previewMail).toHaveBeenCalledOnce());
    vi.mocked(admin.previewMail).mockResolvedValue(answer(4, { html: '<p>Late</p>' }));
    type('Text', 'Late');
    await waitFor(() => expectReady(button('Send to 4 people')));
    await early.answer(answer(4, { html: '<p>Early</p>' }));
    expectReady(button('Send to 4 people'));
    expect(screen.getByTitle('Message preview')).toHaveAttribute('srcdoc', '<p>Late</p>');
  });

  it('keeps why this one failed when an earlier one fails after it', async () => {
    await write();
    let failEarly = (_cause: Error) => {};
    vi.mocked(admin.previewMail)
      .mockClear()
      .mockReturnValueOnce(
        new Promise((_resolve, reject) => {
          failEarly = reject;
        }),
      );
    type('Text', 'Early');
    await waitFor(() => expect(admin.previewMail).toHaveBeenCalledOnce());
    vi.mocked(admin.previewMail).mockRejectedValue(new Error('Late failed'));
    type('Text', 'Late');
    expect(await screen.findByText('Late failed')).toBeInTheDocument();
    await act(async () => failEarly(new Error('Early failed')));
    expect(screen.getByText('Late failed')).toBeInTheDocument();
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
        null,
        false,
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
    await waitFor(() =>
      expect(admin.createMail).toHaveBeenCalledWith(expect.anything(), null, null, false),
    );
  });

  it('checks the time again at the answer, as the server measures it then', async () => {
    // 50 s into 10:00, the current minute can still be scheduled.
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
    expect(screen.queryByText(/may already have been sent/)).not.toBeInTheDocument();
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
