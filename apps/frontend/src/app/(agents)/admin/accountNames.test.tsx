// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Drawer } from '@/components/ui/Drawer';
import { Fact, Facts } from '@/components/ui/Facts';
import type { AccountEntry, AccountIdentity } from '@/lib/api/accounts';
import { lookupAccounts } from '@/lib/api/accountLookup';
import { deferred } from '@/test/deferred';
import { CLOSE_DELAY_MS, OPEN_DELAY_MS } from './AccountAnchor';
import {
  AccountName,
  accountIdOf,
  namesRead,
  rememberAccounts,
  resetAccountNames,
  sameNameKey,
} from './accountNames';

function account(
  id: string,
  fields: Partial<AccountEntry> = {},
  identity: Partial<AccountIdentity> = {},
): AccountEntry {
  return {
    id,
    email: null,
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
    ...fields,
    identity: {
      locale: null,
      email: fields.email ?? null,
      email_verified: true,
      login_name: null,
      phone: null,
      has_password: true,
      identity_verified: true,
      user_name: null,
      label: fields.email ?? id,
      ...identity,
    },
  } as AccountEntry;
}

const ADA = '01M8KVSB4Q2N7X1C9D3F5G8W9Y';
const OTHER_ADA = '01M8KVSBZZZZZZZZZZZZZK0000';

afterEach(cleanup);

describe('AccountName (#1719)', () => {
  it('names the accounts of one render in one lookup and links each to its page', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [account('01ALICE', { email: 'alice@example.edu' })],
    });
    render(
      <>
        <AccountName id="01ALICE" />
        <AccountName id="admin:01ALICE" />
        <AccountName id="01GONE" />
      </>,
    );
    expect(screen.getAllByText('01ALICE')).toHaveLength(2);
    await waitFor(() =>
      expect(screen.getAllByRole('link', { name: 'alice@example.edu' })).toHaveLength(2),
    );
    expect(lookupAccounts).toHaveBeenCalledTimes(1);
    expect(vi.mocked(lookupAccounts).mock.calls[0][0]).toEqual(['01ALICE', '01GONE']);
    const [link] = screen.getAllByRole('link', { name: 'alice@example.edu' });
    expect(link).toHaveAttribute('href', '/admin/users/01ALICE');
    expect(link).not.toHaveAttribute('title');
    expect(screen.getByRole('button', { name: '01GONE' })).toBeInTheDocument();
  });

  it('keeps the id when the lookup fails, and asks again on the next page', async () => {
    vi.mocked(lookupAccounts).mockClear();
    vi.mocked(lookupAccounts).mockRejectedValueOnce(new Error('offline'));
    const first = render(<AccountName id="01BOB" />);
    await waitFor(() => expect(lookupAccounts).toHaveBeenCalledTimes(1));
    expect(screen.getByText('01BOB')).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    first.unmount();
    vi.mocked(lookupAccounts).mockResolvedValueOnce({
      accounts: [account('01BOB', { email: 'bob@example.edu' })],
    });
    render(<AccountName id="01BOB" />);
    expect(await screen.findByRole('link', { name: 'bob@example.edu' })).toBeInTheDocument();
    expect(vi.mocked(lookupAccounts).mock.lastCall?.[0]).toEqual(['01BOB']);
  });

  it('does not ask again for an id whose lookup has not answered', async () => {
    vi.mocked(lookupAccounts).mockClear();
    const answer = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValueOnce(answer.promise);
    render(<AccountName id="01CAROL" />);
    await waitFor(() => expect(lookupAccounts).toHaveBeenCalledTimes(1));
    // A row drawn meanwhile.
    render(<AccountName id="01CAROL" />);
    await act(async () => {});
    expect(lookupAccounts).toHaveBeenCalledTimes(1);
    await act(async () =>
      answer.resolve({ accounts: [account('01CAROL', { email: 'carol@example.edu' })] }),
    );
    expect(screen.getAllByRole('link', { name: 'carol@example.edu' })).toHaveLength(2);
  });

  it('asks once more, and no more than once, for a view that asked during a lookup that failed', async () => {
    vi.mocked(lookupAccounts).mockReset();
    const answer = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValueOnce(answer.promise);
    vi.mocked(lookupAccounts).mockRejectedValue(new Error('offline'));
    render(<AccountName id="01DAVE" />);
    render(<AccountName id="01ERIN" />);
    await waitFor(() => expect(lookupAccounts).toHaveBeenCalledTimes(1));
    expect(vi.mocked(lookupAccounts).mock.calls[0][0]).toEqual(['01DAVE', '01ERIN']);
    render(<AccountName id="01DAVE" />);
    await act(async () => answer.reject(new Error('offline')));
    // The id asked for meanwhile, and not the one whose only view has had its attempt.
    expect(
      vi
        .mocked(lookupAccounts)
        .mock.calls.slice(1)
        .map(([ids]) => ids),
    ).toEqual([['01DAVE']]);
    await act(async () => {});
    expect(lookupAccounts).toHaveBeenCalledTimes(2);

    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [account('01DAVE', { email: 'dave@example.edu' })],
    });
    render(<AccountName id="01DAVE" />);
    expect(await screen.findAllByRole('link', { name: 'dave@example.edu' })).toHaveLength(3);
  });

  it('names a view that asked during a lookup that failed', async () => {
    vi.mocked(lookupAccounts).mockReset();
    const answer = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValueOnce(answer.promise);
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [account('01FAY', { email: 'fay@example.edu' })],
    });
    render(<AccountName id="01FAY" />);
    await waitFor(() => expect(lookupAccounts).toHaveBeenCalledTimes(1));
    render(<AccountName id="01FAY" />);
    await act(async () => answer.reject(new Error('offline')));
    expect(await screen.findAllByRole('link', { name: 'fay@example.edu' })).toHaveLength(2);
  });

  it('reads an admin actor as its account', () => {
    expect(accountIdOf('admin:01X')).toBe('01X');
    expect(accountIdOf('01X')).toBe('01X');
  });
});

describe('the identity element', () => {
  it('names an account by its name, then its email, login name or phone', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [
        account('01NAMED', { email: 'ada@example.edu' }, { user_name: 'Ada Lovelace' }),
        account('01LOGIN', {}, { login_name: 'grace', label: 'grace' }),
        account('01PHONE', {}, { phone: '+1 555 0100', label: '+1 555 0100' }),
        account(ADA),
      ],
    });
    render(
      <>
        <AccountName id="01NAMED" />
        <AccountName id="01LOGIN" />
        <AccountName id="01PHONE" />
        <AccountName id={ADA} />
      </>,
    );
    const named = await screen.findByRole('link', { name: 'Ada Lovelace ada@example.edu' });
    expect(named).toHaveAttribute('href', '/admin/users/01NAMED');
    expect(screen.getByRole('link', { name: 'grace' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '+1 555 0100' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Unnamed user …5G8W9Y' })).toHaveAttribute(
      'href',
      `/admin/users/${ADA}`,
    );
  });

  it('shows the name a record kept, and the end of the id, for an account that is gone', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({ accounts: [] });
    render(<AccountName id={`admin:${ADA}`} recorded="Ada" deleted />);
    const name = await screen.findByRole('button', { name: 'Ada …5G8W9Y' });
    await waitFor(() => expect(lookupAccounts).toHaveBeenCalled());
    expect(name.parentElement).toHaveTextContent('Ada …5G8W9Y Closed');
    fireEvent.focus(name);
    const card = screen.getByRole('group', { name: 'About Ada' });
    expect(card).toHaveTextContent('No account has this ID now.');
    expect(card).toHaveTextContent(ADA);
  });

  it('has the email whole on a line of its own in a fact, and the state on another', async () => {
    const ada = account(ADA, { email: 'ada@example.edu', status: 'suspended' });
    vi.mocked(lookupAccounts).mockResolvedValue({ accounts: [ada] });
    ada.identity!.user_name = 'Ada';
    render(
      <Facts>
        <Fact label="Owner">
          <AccountName id={ADA} stacked />
        </Fact>
      </Facts>,
    );
    const link = await screen.findByRole('link', { name: 'Ada ada@example.edu' });
    expect(screen.getByRole('definition')).toHaveTextContent('Ada ada@example.edu Suspended');
    expect(within(link).getByText('ada@example.edu')).toHaveClass('block');
    expect(link.innerHTML).not.toContain('truncate');
  });

  it('has the second line in a fact before the account is read, and for one without a name', async () => {
    const answer = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValue(answer.promise);
    render(
      <Facts>
        <Fact label="Owner">
          <AccountName id={ADA} stacked />
        </Fact>
      </Facts>,
    );
    const second = () => screen.getByRole('definition').querySelector('.block')!;
    expect(second().querySelector('.ui-bone')).toBeInTheDocument();
    const unnamed = account(ADA, { email: 'ada@example.edu' });
    await act(async () => answer.resolve({ accounts: [unnamed] }));
    expect(await screen.findByRole('link', { name: 'ada@example.edu' })).toBeInTheDocument();
    expect(second()).toHaveTextContent(/^Unnamed user$/);
    expect(second().querySelector('.ui-bone')).toBeNull();
  });

  it('says on the second line of a fact that there is no account, or that it was not read', async () => {
    const gone = () => Promise.resolve({ accounts: [] });
    const broken = () => Promise.reject(new Error('Bad gateway'));
    for (const [lookup, words] of [
      [gone, 'No such user'],
      [broken, 'Could not be read'],
    ] as const) {
      resetAccountNames();
      vi.mocked(lookupAccounts).mockImplementation(lookup);
      const { unmount } = render(
        <Facts>
          <Fact label="Owner">
            <AccountName id={ADA} stacked />
          </Fact>
        </Facts>,
      );
      expect(await screen.findByText(words)).toHaveClass('block');
      unmount();
    }
  });

  it('does not say that it was not read while it is asked for again', async () => {
    vi.mocked(lookupAccounts).mockReset().mockRejectedValueOnce(new Error('Bad gateway'));
    const fact = (
      <Facts>
        <Fact label="Owner">
          <AccountName id={ADA} stacked />
        </Fact>
      </Facts>
    );
    const { unmount } = render(fact);
    expect(await screen.findByText('Could not be read')).toBeInTheDocument();
    unmount();
    const answer = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReturnValueOnce(answer.promise);
    render(fact);
    expect(screen.queryByText('Could not be read')).not.toBeInTheDocument();
    await act(async () => answer.resolve({ accounts: [account(ADA, {}, { user_name: 'Ada' })] }));
    expect(screen.getByRole('link', { name: /^Ada/ })).toBeInTheDocument();
  });

  it('says Erased, not Closed, for an account erased since, from the record or the account', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [account('01ERASED', { status: 'deleted', erased_at: '2026-12-01T00:00:00Z' })],
    });
    render(
      <>
        <AccountName id={ADA} recorded="Ada" deleted erased />
        <AccountName id="01ERASED" />
      </>,
    );
    const erased = await screen.findByRole('link', { name: 'Unnamed user 01ERASED' });
    expect(erased.parentElement).toHaveTextContent(/Erased$/);
    expect(screen.getByRole('button', { name: 'Ada …5G8W9Y' }).parentElement).toHaveTextContent(
      'Ada …5G8W9Y Erased',
    );
  });

  it('opens a card with the full id on keyboard focus, which Tab reaches and Escape closes', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [account(ADA, { email: 'ada@example.edu' }, { user_name: 'Ada' })],
    });
    render(<AccountName id={ADA} />);
    const link = await screen.findByRole('link', { name: 'Ada ada@example.edu' });
    expect(screen.queryByRole('group')).not.toBeInTheDocument();

    fireEvent.focus(link);

    const card = screen.getByRole('group', { name: 'About Ada' });
    expect(within(card).getByText(ADA)).toBeInTheDocument();
    const copy = within(card).getByRole('button', { name: 'Copy the account ID' });
    // The card follows the name in the document, so Tab moves from one into the other.
    expect(link.compareDocumentPosition(copy) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.blur(link, { relatedTarget: copy });
    copy.focus();
    expect(card).toBeInTheDocument();
    fireEvent.click(copy);
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(ADA));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Account ID copied'));

    fireEvent.keyDown(copy, { key: 'Escape' });

    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    expect(link).toHaveFocus();
  });

  it('keeps a card focus opened when Enter or Space clicks the button that has focus', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({ accounts: [] });
    render(<AccountName id={ADA} recorded="Ada" deleted />);
    await waitFor(() => expect(lookupAccounts).toHaveBeenCalled());
    const name = screen.getByRole('button', { name: 'Ada …5G8W9Y' });

    fireEvent.focus(name);
    fireEvent.click(name);

    expect(screen.getByRole('group', { name: 'About Ada' })).toBeInTheDocument();
    expect(name).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(name);
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
  });
});

function listed(...accounts: AccountEntry[]) {
  act(() => rememberAccounts(accounts));
}

function element(name: string): HTMLElement {
  return screen.getByRole('link', { name }).parentElement as HTMLElement;
}

function wait(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

describe('the card and the pointer', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('opens once the pointer rests for the delay, not on a shorter pass, and closes when it leaves', () => {
    vi.useFakeTimers();
    listed(account(ADA, { email: 'ada@example.edu' }));
    render(<AccountName id={ADA} />);
    const name = element('ada@example.edu');

    fireEvent.pointerEnter(name, { pointerType: 'mouse' });
    wait(OPEN_DELAY_MS - 1);
    fireEvent.pointerLeave(name, { pointerType: 'mouse' });
    wait(OPEN_DELAY_MS);
    expect(screen.queryByRole('group')).not.toBeInTheDocument();

    fireEvent.pointerEnter(name, { pointerType: 'mouse' });
    wait(OPEN_DELAY_MS - 1);
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    wait(1);
    expect(screen.getByRole('group', { name: 'About ada@example.edu' })).toHaveTextContent(ADA);

    fireEvent.pointerLeave(name, { pointerType: 'mouse' });
    wait(CLOSE_DELAY_MS - 1);
    expect(screen.getByRole('group')).toBeInTheDocument();
    wait(1);
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
  });

  it('does not open on a press, whose focus is not a keyboard’s', () => {
    vi.useFakeTimers();
    listed(account(ADA, { email: 'ada@example.edu' }));
    render(<AccountName id={ADA} />);
    const link = screen.getByRole('link', { name: 'ada@example.edu' });

    fireEvent.pointerDown(link, { pointerType: 'mouse' });
    fireEvent.focus(link);

    expect(screen.queryByRole('group')).not.toBeInTheDocument();
  });

  it('shows one card at a time', () => {
    vi.useFakeTimers();
    listed(
      account(ADA, { email: 'ada@example.edu' }),
      account('01GRACE', { email: 'grace@example.edu' }),
    );
    render(
      <>
        <AccountName id={ADA} />
        <AccountName id="01GRACE" />
      </>,
    );
    // Focus keeps the first card open after the pointer moves on.
    fireEvent.focus(screen.getByRole('link', { name: 'ada@example.edu' }));
    expect(screen.getByRole('group', { name: 'About ada@example.edu' })).toBeInTheDocument();

    fireEvent.pointerEnter(element('grace@example.edu'), { pointerType: 'mouse' });
    wait(OPEN_DELAY_MS);

    expect(screen.getAllByRole('group')).toHaveLength(1);
    expect(screen.getByRole('group', { name: 'About grace@example.edu' })).toBeInTheDocument();
  });

  it('closes a card the pointer opened on Escape, wherever focus is, and leaves focus there', () => {
    vi.useFakeTimers();
    listed(account(ADA, { email: 'ada@example.edu' }));
    const page = vi.fn();
    render(
      <div onKeyDown={page}>
        <input aria-label="Search" />
        <AccountName id={ADA} />
      </div>,
    );
    const search = screen.getByRole('textbox', { name: 'Search' });
    search.focus();
    fireEvent.pointerEnter(element('ada@example.edu'), { pointerType: 'mouse' });
    wait(OPEN_DELAY_MS);
    expect(screen.getByRole('group')).toBeInTheDocument();

    fireEvent.keyDown(search, { key: 'Escape' });

    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    expect(search).toHaveFocus();
    expect(page).not.toHaveBeenCalled();
    fireEvent.keyDown(search, { key: 'Escape' });
    expect(page).toHaveBeenCalledTimes(1);
  });

  it('closes over a dialog on Escape, and leaves the dialog open', () => {
    listed(account(ADA, { email: 'ada@example.edu' }));
    const onClose = vi.fn();
    render(
      <Drawer title="Entry" onClose={onClose}>
        <AccountName id={ADA} />
      </Drawer>,
    );
    const name = screen.getByRole('link', { name: 'ada@example.edu' });
    act(() => name.focus());
    expect(screen.getByRole('group', { name: 'About ada@example.edu' })).toBeInTheDocument();

    fireEvent.keyDown(name, { key: 'Escape' });
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(name).toHaveFocus();
    fireEvent.keyDown(name, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('keeps a card the pointer opened when its button is clicked, until a second click', () => {
    vi.useFakeTimers();
    render(<AccountName id={ADA} recorded="Ada" />);
    const name = screen.getByRole('button', { name: 'Ada …5G8W9Y' });
    fireEvent.pointerEnter(name.parentElement as HTMLElement, { pointerType: 'mouse' });
    wait(OPEN_DELAY_MS);
    expect(screen.getByRole('group', { name: 'About Ada' })).toBeInTheDocument();

    fireEvent.pointerDown(name, { pointerType: 'mouse' });
    fireEvent.focus(name);
    fireEvent.click(name);
    fireEvent.pointerLeave(name.parentElement as HTMLElement, { pointerType: 'mouse' });
    wait(CLOSE_DELAY_MS);

    expect(screen.getByRole('group', { name: 'About Ada' })).toBeInTheDocument();
    fireEvent.click(name);
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
  });

  it('leaves no timer behind when the name is pressed and the page goes', () => {
    vi.useFakeTimers();
    listed(account(ADA, { email: 'ada@example.edu' }));
    const { unmount } = render(<AccountName id={ADA} />);

    fireEvent.pointerDown(screen.getByRole('link', { name: 'ada@example.edu' }), {
      pointerType: 'mouse',
    });
    unmount();

    expect(vi.getTimerCount()).toBe(0);
  });

  it('sets no timer for a copy that finishes after the card closed', async () => {
    vi.useFakeTimers();
    let finish = () => {};
    const writeText = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          finish = resolve;
        }),
    );
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    listed(account(ADA, { email: 'ada@example.edu' }));
    render(<AccountName id={ADA} />);
    fireEvent.focus(screen.getByRole('link', { name: 'ada@example.edu' }));
    fireEvent.click(screen.getByRole('button', { name: 'Copy the account ID' }));
    expect(writeText).toHaveBeenCalledWith(ADA);
    fireEvent.keyDown(document.body, { key: 'Escape' });
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    // The link has its own timer, for prefetching; the copy adds none.
    const timers = vi.getTimerCount();
    await act(async () => finish());

    expect(vi.getTimerCount()).toBe(timers);
  });
});

describe('the card on touch', () => {
  it('opens from a tap on the initial, where a tap on the name follows its link', () => {
    listed(account(ADA, { email: 'ada@example.edu' }));
    render(<AccountName id={ADA} />);
    const link = screen.getByRole('link', { name: 'ada@example.edu' });
    fireEvent.pointerDown(link, { pointerType: 'touch' });
    fireEvent.focus(link);
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    fireEvent.blur(link);

    const initial = screen.getByRole('button', { name: 'About ada@example.edu' });
    fireEvent.pointerDown(initial, { pointerType: 'touch' });
    fireEvent.focus(initial);
    fireEvent.click(initial);

    expect(screen.getByRole('group', { name: 'About ada@example.edu' })).toHaveTextContent(ADA);
    expect(initial).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(initial);
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
    fireEvent.click(initial);
    expect(screen.getByRole('group')).toBeInTheDocument();
    fireEvent.pointerDown(document.body, { pointerType: 'touch' });
    expect(screen.queryByRole('group')).not.toBeInTheDocument();
  });

  it('keeps the initial out of the Tab order, since focus on the name opens the card', () => {
    listed(account(ADA, { email: 'ada@example.edu' }));
    render(<AccountName id={ADA} />);
    expect(screen.getByRole('button', { name: 'About ada@example.edu' })).toHaveAttribute(
      'tabindex',
      '-1',
    );
  });
});

describe('the same-name mark', () => {
  it('compares names as the server does', () => {
    expect(sameNameKey('  Ada   Lovelace ')).toBe(sameNameKey('ada lovelace'));
  });

  it('marks two accounts on the page with one name, and names the other in the card', async () => {
    vi.mocked(lookupAccounts).mockResolvedValue({
      accounts: [
        account(ADA, { email: 'ada@example.edu' }, { user_name: 'Ada Lovelace' }),
        account(OTHER_ADA, { email: 'other@example.org' }, { user_name: 'ada  lovelace' }),
        account('01GRACE', { email: 'grace@example.edu' }, { user_name: 'Grace' }),
      ],
    });
    render(
      <>
        <AccountName id={ADA} />
        <AccountName id={OTHER_ADA} />
        <AccountName id="01GRACE" />
      </>,
    );
    const first = await screen.findByRole('link', { name: 'Ada Lovelace ada@example.edu' });
    expect(screen.getAllByRole('img', { name: 'Same name as another account' })).toHaveLength(2);

    fireEvent.focus(first);

    const card = screen.getByRole('group', { name: 'About Ada Lovelace' });
    expect(within(card).getByRole('link', { name: 'other@example.org' })).toHaveAttribute(
      'href',
      `/admin/users/${OTHER_ADA}`,
    );
  });

  it('uses the server count for an application waiting for review', () => {
    const waiting = account(ADA, { email: 'ada@example.edu' }, { user_name: 'Ada' });
    waiting.same_name = {
      total: 4,
      accounts: [{ id: OTHER_ADA, label: 'other@example.org', is_admin: true }],
    };
    // People's list is read in full, so its accounts need no lookup.
    act(() => rememberAccounts([waiting]));
    render(<AccountName id={ADA} />);
    const link = screen.getByRole('link', { name: 'Ada ada@example.edu' });
    expect(screen.getByRole('img', { name: 'Same name as another account' })).toBeInTheDocument();

    fireEvent.focus(link);

    const card = screen.getByRole('group', { name: 'About Ada' });
    expect(within(card).getByRole('link', { name: 'other@example.org' })).toBeInTheDocument();
    expect(card).toHaveTextContent('and 3 more');
  });
});

describe('a page that waits for the names in its facts', () => {
  afterEach(() => vi.useRealTimers());
  const ended = async (ids: (string | null)[]) => {
    const end = vi.fn();
    void namesRead(ids).then(end);
    await act(() => vi.advanceTimersByTimeAsync(0));
    return end;
  };

  it('goes on once they are read, or could not be, and at once for what is known', async () => {
    vi.useFakeTimers();
    const answer = deferred<Awaited<ReturnType<typeof lookupAccounts>>>();
    vi.mocked(lookupAccounts).mockReset().mockReturnValueOnce(answer.promise);
    const first = await ended([`admin:${ADA}`, null]);
    expect(first).not.toHaveBeenCalled();
    await act(async () => answer.resolve({ accounts: [account(ADA)] }));
    expect(first).toHaveBeenCalled();
    expect(await ended([ADA])).toHaveBeenCalled();
    expect(await ended([null])).toHaveBeenCalled();
    expect(lookupAccounts).toHaveBeenCalledTimes(1);
    vi.mocked(lookupAccounts).mockRejectedValueOnce(new Error('Bad gateway'));
    expect(await ended(['01OTHER'])).toHaveBeenCalled();
  });

  it('asks for a name that could not be read again after half a minute, and not before', async () => {
    vi.useFakeTimers();
    vi.mocked(lookupAccounts).mockReset().mockRejectedValue(new Error('Bad gateway'));
    await ended([ADA]);
    await act(() => vi.advanceTimersByTimeAsync(29_000));
    expect(await ended([ADA])).toHaveBeenCalled();
    expect(lookupAccounts).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(await ended([ADA])).toHaveBeenCalled();
    expect(lookupAccounts).toHaveBeenCalledTimes(2);
  });

  it('goes on after a second without them, and does not wait for them again', async () => {
    vi.useFakeTimers();
    vi.mocked(lookupAccounts).mockReturnValue(new Promise(() => {}));
    const end = await ended([ADA]);
    await act(() => vi.advanceTimersByTimeAsync(990));
    expect(end).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(10));
    expect(end).toHaveBeenCalled();
    expect(await ended([ADA])).toHaveBeenCalled();
  });
});
