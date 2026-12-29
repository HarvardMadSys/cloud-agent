// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import {
  forgetKeptSignIn,
  getSubscriptionState,
  type SubscriptionState,
} from '@/lib/api/subscriptionLogins';
import { held, press } from '@/test/heldRequest';
import { subscriptionState, useLastSubscriptions } from '../agents/subscriptionState';
import { notifyKeptSignInsChanged } from '../agents/composer/subscriptionSignInEvents';
import { KeptSignInsCard } from './KeptSignInsCard';

const session = vi.hoisted(() => ({ account: 'alice' }));
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<object>()),
  useSignedInAccount: () => session.account,
}));
vi.mock('@/lib/api/subscriptionLogins', () => ({
  getSubscriptionState: vi.fn(),
  forgetKeptSignIn: vi.fn(),
}));

const SIGN_INS = {
  Codex: { runtime: 'codex', agent: 'Codex', account: 'ChatGPT' },
  Grok: { runtime: 'grok', agent: 'Grok Build', account: 'Grok' },
};
const state = (...names: (keyof typeof SIGN_INS)[]): SubscriptionState => ({
  kept: names.map((name) => SIGN_INS[name]),
  snapshots: [],
});

/** The next read, to be answered when the test chooses. */
function nextRead() {
  const read = held<SubscriptionState>();
  vi.mocked(getSubscriptionState).mockReturnValueOnce(read.promise);
  return read;
}

async function visit(...names: (keyof typeof SIGN_INS)[]) {
  const read = nextRead();
  const view = render(<KeptSignInsCard />);
  await read.answer(state(...names));
  return view;
}

const listed = () =>
  screen.queryAllByText(/your .+ plan$/).map((row) => row.textContent!.split(' ')[0]);
const changedElsewhere = () => act(async () => notifyKeptSignInsChanged());
const forgetCodex = () =>
  press(screen.getByRole('button', { name: 'Forget your ChatGPT sign-in for Codex' }));

beforeEach(() => {
  clearAccountResources();
  session.account = 'alice';
  vi.mocked(getSubscriptionState).mockReturnValue(new Promise(() => undefined));
  // As the real one: it tells everyone before it returns.
  vi.mocked(forgetKeptSignIn).mockImplementation(async () => notifyKeptSignInsChanged());
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('opens with the sign-ins as last read, and keeps them when a read fails', async () => {
  (await visit('Codex')).unmount();
  const read = nextRead();
  render(<KeptSignInsCard />);
  expect(listed()).toEqual(['Codex']);
  await read.refuse(new Error('offline'));
  expect(listed()).toEqual(['Codex']);
  expect(screen.queryByRole('alert')).toBeNull();
});

it('comes with the first read that succeeds, after one that failed', async () => {
  const failed = nextRead();
  render(<KeptSignInsCard />);
  await failed.refuse(new Error('offline'));
  expect(listed()).toEqual([]);
  const read = nextRead();
  await changedElsewhere();
  await read.answer(state('Codex'));
  expect(listed()).toEqual(['Codex']);
});

it('reads again when a sign-in changes elsewhere, and does not show the read before', async () => {
  (await visit('Codex')).unmount();
  const [before, after] = [nextRead(), nextRead()];
  render(<KeptSignInsCard />);
  await changedElsewhere();
  expect(getSubscriptionState).toHaveBeenCalledTimes(3);
  await before.answer(state());
  expect(listed()).toEqual(['Codex']);
  await after.answer(state('Codex', 'Grok'));
  expect(listed()).toEqual(['Codex', 'Grok']);
});

it('does not bring back a sign-in forgotten while a read is out, here or on the next visit', async () => {
  const view = await visit('Codex', 'Grok');
  const read = nextRead();
  await changedElsewhere();
  forgetCodex();
  await waitFor(() => expect(listed()).toEqual(['Grok']));
  await read.answer(state('Codex', 'Grok'));
  expect(listed()).toEqual(['Grok']);
  view.unmount();
  render(<KeptSignInsCard />);
  expect(listed()).not.toContain('Codex');
});

/** What the account menu shows the quota of: the last answer, which it never asks for itself. */
function Menu() {
  const names = useLastSubscriptions(session.account)?.kept.map((item) => item.agent);
  return <p data-testid="menu">{names?.join()}</p>;
}
const menu = () => screen.getByTestId('menu').textContent;

it('takes a forgotten sign-in off the account menu at once, and reads the list again once', async () => {
  const first = nextRead();
  const page = () => (
    <>
      <KeptSignInsCard />
      <Menu />
    </>
  );
  const view = render(page());
  await first.answer(state('Codex', 'Grok'));
  expect(menu()).toBe('Codex,Grok Build');
  const read = nextRead();
  forgetCodex();
  await waitFor(() => expect(listed()).toEqual(['Grok']));
  expect(menu()).toBe('Grok Build');
  expect(getSubscriptionState).toHaveBeenCalledTimes(2);
  view.unmount();

  // The next visit has what is left at once, while that read is still out.
  render(page());
  expect(listed()).toEqual(['Grok']);
  await read.answer(state('Grok'));
  expect(menu()).toBe('Grok Build');
  expect(listed()).toEqual(['Grok']);
});

it('keeps what is left, for the next visit too, when the read after forgetting one fails', async () => {
  const view = await visit('Codex', 'Grok');
  const read = nextRead();
  forgetCodex();
  await waitFor(() => expect(listed()).toEqual(['Grok']));
  await read.refuse(new Error('offline'));
  expect(listed()).toEqual(['Grok']);
  expect(screen.queryByRole('alert')).toBeNull();
  view.unmount();
  render(<KeptSignInsCard />);
  expect(listed()).toEqual(['Grok']);
});

it('reads again after a change elsewhere that came while forgetting one failed', async () => {
  const view = await visit('Codex');
  const forgotten = held<void>();
  vi.mocked(forgetKeptSignIn).mockReturnValue(forgotten.promise);
  forgetCodex();
  const read = nextRead();
  await changedElsewhere();
  await forgotten.refuse(new Error('unavailable'));
  expect(getSubscriptionState).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('alert')).toBeInTheDocument();
  await read.refuse(new Error('offline'));
  expect(listed()).toEqual(['Codex']);

  // The list from before that change is not what the next visit opens with.
  view.unmount();
  render(<KeptSignInsCard />);
  expect(listed()).toEqual([]);
});

it.each(['is out', 'has failed'])(
  'keeps a sign-in off the account menu that is forgotten while the read after a change elsewhere %s',
  async (how) => {
    const first = nextRead();
    render(
      <>
        <KeptSignInsCard />
        <Menu />
      </>,
    );
    await first.answer(state('Codex', 'Grok'));
    const elsewhere = nextRead();
    await changedElsewhere();
    if (how === 'has failed') await elsewhere.refuse(new Error('offline'));
    const read = nextRead();
    forgetCodex();
    await waitFor(() => expect(listed()).toEqual(['Grok']));
    expect(menu()).toBe('Grok Build');
    if (how === 'is out') await elsewhere.answer(state('Codex', 'Grok'));
    await read.refuse(new Error('offline'));
    expect(listed()).toEqual(['Grok']);
    expect(menu()).not.toContain('Codex');
    expect(subscriptionState.last('alice')?.kept).toEqual([SIGN_INS.Grok]);
  },
);

it('waits for the read after a change elsewhere when it opens again before that has ended', async () => {
  const view = await visit('Codex');
  const read = nextRead();
  await changedElsewhere();
  view.unmount();
  render(<KeptSignInsCard />);
  expect(listed()).toEqual([]);
  await read.answer(state('Codex', 'Grok'));
  expect(listed()).toEqual(['Codex', 'Grok']);
});

it('does not open with the sign-ins from before a change that could not be read', async () => {
  const view = await visit('Codex');
  const read = nextRead();
  await changedElsewhere();
  await read.refuse(new Error('offline'));
  expect(listed()).toEqual(['Codex']);
  view.unmount();
  render(<KeptSignInsCard />);
  expect(listed()).toEqual([]);
});

it('shows no sign-in of an account once another has signed in', async () => {
  const view = await visit('Codex');
  session.account = 'bob';
  const read = nextRead();
  view.rerender(<KeptSignInsCard />);
  expect(listed()).toEqual([]);
  await read.answer(state());
  expect(screen.queryByRole('region', { name: 'Your subscriptions' })).toBeNull();
});
