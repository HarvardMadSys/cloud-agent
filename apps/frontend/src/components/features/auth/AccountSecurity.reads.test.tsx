// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { getAuthOptions, type AccountIdentity } from '@/lib/api/accounts';
import { getOwnAccount } from '@/lib/api/accountSelf';
import { accountIdentity, phoneAuthOptions } from '@/test/accounts';
import { held, press } from '@/test/heldRequest';
import { AccountSecurity } from './AccountSecurity';

const session = vi.hoisted(() => ({ account: 'alice' }));
vi.mock('@/components/providers/AuthProvider', () => ({
  useSignedInAccount: () => session.account,
}));
vi.mock('@/lib/api/accounts', () => ({ getAuthOptions: vi.fn() }));
vi.mock('@/lib/api/accountSelf', () => ({ getOwnAccount: vi.fn() }));
vi.mock('@/lib/api/userProfile', () => ({ getUserProfile: () => new Promise(() => undefined) }));
// A row whose change has just been made.
vi.mock('./AccountSignInRows', () => ({
  PhoneRow: ({ onChanged }: { onChanged: () => void }) => (
    <button onClick={onChanged}>Change phone</button>
  ),
  ProviderRow: () => null,
}));

const named = (name: string) => accountIdentity({ login_name: name, user_name: name, label: name });
const page = () => <AccountSecurity userId={session.account} />;
const offline = new Error('The account is out of reach.');

/** The next read of the account, to be answered when the test chooses. */
function nextRead() {
  const read = held<AccountIdentity>();
  vi.mocked(getOwnAccount).mockReturnValueOnce(read.promise);
  return read;
}

/** A visit that has read `name`, and is over. */
async function visited(name: string) {
  const read = nextRead();
  const view = render(page());
  await read.answer(named(name));
  view.unmount();
}

const shows = (name: string) => screen.queryAllByText(name).length > 0;

beforeEach(() => {
  clearAccountResources();
  session.account = 'alice';
  vi.mocked(getOwnAccount).mockReturnValue(new Promise(() => undefined));
  vi.mocked(getAuthOptions).mockResolvedValue(phoneAuthOptions());
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('says that it is loading until the account is read, then shows it', async () => {
  const read = nextRead();
  render(page());
  expect(screen.getByText('Loading…')).toBeInTheDocument();
  await read.answer(named('first'));
  expect(shows('first')).toBe(true);
  expect(screen.queryByText('Loading…')).toBeNull();
});

it('says why the account could not be read, in place of the loading line', async () => {
  const read = nextRead();
  render(page());
  await read.refuse(offline);
  expect(screen.getByRole('alert')).toHaveTextContent('The account is out of reach.');
  expect(screen.queryByText('Loading…')).toBeNull();
});

it('opens with the account as last read, and keeps it under the reason when a read fails', async () => {
  await visited('first');
  const read = nextRead();
  render(page());
  expect(shows('first')).toBe(true);
  await read.refuse(offline);
  expect(screen.getByRole('alert')).toHaveTextContent('The account is out of reach.');
  expect(shows('first')).toBe(true);
});

it('reads the account again after a change, and not from a read sent before it', async () => {
  await visited('first');
  const before = nextRead();
  render(page());
  const after = nextRead();
  press(screen.getByRole('button', { name: 'Change phone' }));
  await act(async () => {});
  expect(getOwnAccount).toHaveBeenCalledTimes(3);
  await before.answer(named('before'));
  expect(shows('before')).toBe(false);
  await after.answer(named('after'));
  expect(shows('after')).toBe(true);
});

it('does not open with the account from before a change that no read has shown', async () => {
  const read = nextRead();
  const view = render(page());
  await read.answer(named('first'));
  const after = nextRead();
  press(screen.getByRole('button', { name: 'Change phone' }));
  await act(async () => {});
  await after.refuse(offline);
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(shows('first')).toBe(true);
  view.unmount();
  render(page());
  expect(shows('first')).toBe(false);
});

it('says that it is loading to a reader who comes back before the read after a change has ended', async () => {
  const read = nextRead();
  const view = render(page());
  await read.answer(named('first'));
  const after = nextRead();
  press(screen.getByRole('button', { name: 'Change phone' }));
  await act(async () => {});
  view.unmount();
  render(page());
  expect(screen.getByText('Loading…')).toBeInTheDocument();
  await after.answer(named('after'));
  expect(shows('after')).toBe(true);
});

it('shows nothing of an account once another has signed in', async () => {
  const read = nextRead();
  const view = render(page());
  await read.answer(named('first'));
  session.account = 'bob';
  view.rerender(page());
  expect(shows('first')).toBe(false);
  expect(screen.getByText('Loading…')).toBeInTheDocument();
});

it('goes by the options as last read when they cannot be read again', async () => {
  vi.mocked(getAuthOptions).mockResolvedValue(phoneAuthOptions({ email_delivery: false }));
  await visited('first');
  vi.mocked(getAuthOptions).mockRejectedValue(offline);
  const read = nextRead();
  render(page());
  await read.answer(named('first'));
  expect(screen.queryByRole('button', { name: /email/ })).toBeNull();
});
