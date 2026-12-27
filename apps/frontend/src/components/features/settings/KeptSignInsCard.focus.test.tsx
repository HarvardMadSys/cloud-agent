// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  forgetKeptSignIn,
  getSubscriptionState,
  type KeptSignIn,
} from '@/lib/api/subscriptionLogins';
import { KeptSignInsCard } from './KeptSignInsCard';
import { press } from '@/test/heldRequest';

// A browser takes focus from a disabled button, and from one removed.

vi.mock('@/lib/api/subscriptionLogins', () => ({
  getSubscriptionState: vi.fn(),
  forgetKeptSignIn: vi.fn(),
}));

function kept(runtime: string, agent: string, account: string): KeptSignIn {
  return { runtime, agent, account };
}
const codex = kept('codex', 'Codex', 'ChatGPT');
const grok = kept('grok', 'Grok Build', 'Grok');
const muse = kept('muse', 'Muse Code', 'Meta');

const forgetOf = (item: KeptSignIn) =>
  screen.getByRole('button', { name: `Forget your ${item.account} sign-in for ${item.agent}` });
const rowOf = (item: KeptSignIn) => `${item.agent} · your ${item.account} plan`;

async function forgotten(item: KeptSignIn) {
  press(forgetOf(item));
  await waitFor(() => expect(screen.queryByText(rowOf(item))).toBeNull());
}

beforeEach(() => {
  vi.mocked(getSubscriptionState)
    .mockReset()
    .mockResolvedValue({ kept: [codex, grok, muse], snapshots: [] });
  vi.mocked(forgetKeptSignIn).mockReset().mockResolvedValue();
});
afterEach(cleanup);

it('keeps focus on Forget while its sign-in is forgotten, and after a failure', async () => {
  let refuse!: (cause: Error) => void;
  vi.mocked(forgetKeptSignIn).mockReturnValueOnce(
    new Promise((_resolve, reject) => {
      refuse = reject;
    }),
  );
  render(<KeptSignInsCard />);
  await screen.findByText(rowOf(grok));
  const forget = forgetOf(grok);
  press(forget);
  expect(forget).toHaveAttribute('aria-disabled', 'true');
  expect(forget).toBeEnabled();
  expect(forget).toHaveFocus();
  fireEvent.click(forget);
  fireEvent.click(forgetOf(codex));
  expect(forgetKeptSignIn).toHaveBeenCalledOnce();

  await act(async () => refuse(new Error('unavailable')));
  expect(await screen.findByRole('alert')).toHaveTextContent('could not be forgotten');
  expect(forget).toHaveAttribute('aria-disabled', 'false');
  expect(forget).toHaveFocus();
});

it('moves focus to the next row’s Forget, else the one before, else the line saying none is kept', async () => {
  render(<KeptSignInsCard />);
  await screen.findByText(rowOf(grok));

  await forgotten(grok);
  expect(forgetOf(muse)).toHaveFocus();

  await forgotten(muse);
  expect(forgetOf(codex)).toHaveFocus();

  await forgotten(codex);
  const card = screen.getByRole('region', { name: 'Your subscriptions' });
  expect(card).toHaveTextContent('No sign-ins are kept for your tasks now.');
  expect(screen.getByRole('status')).toHaveFocus();
});
