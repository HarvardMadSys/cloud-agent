// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  forgetKeptSignIn,
  getSubscriptionState,
  type SubscriptionState,
  type KeptSignIn,
  type SubscriptionSnapshot,
} from '@/lib/api/subscriptionLogins';
import { notifyKeptSignInsChanged } from '../agents/composer/subscriptionSignInEvents';

import { expectReady } from '@/test/heldRequest';
import { deferred } from '@/test/deferred';
import { KeptSignInsCard } from './KeptSignInsCard';
import { subscriptionState } from '@/components/features/agents/settingsReads';

vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<object>()),
  useSignedInAccount: () => 'alice',
}));

vi.mock('@/lib/api/subscriptionLogins', () => ({
  getSubscriptionState: vi.fn(),
  forgetKeptSignIn: vi.fn(),
}));

const codex: KeptSignIn = {
  runtime: 'codex',
  agent: 'Codex',
  account: 'ChatGPT',
};
const grok: KeptSignIn = {
  runtime: 'grok',
  agent: 'Grok Build',
  account: 'Grok',
};

beforeEach(() => {
  subscriptionState.empty();
  vi.mocked(getSubscriptionState).mockReset();
  vi.mocked(forgetKeptSignIn).mockReset().mockResolvedValue();
});
afterEach(() => cleanup());

describe('the sign-ins kept for an owner’s chats, in Settings', () => {
  it('lists each agent and account, and forgets the one asked', async () => {
    vi.mocked(getSubscriptionState).mockResolvedValue({ kept: [codex, grok], snapshots: [] });
    render(<KeptSignInsCard />);

    const card = await screen.findByRole('region', { name: 'Your subscriptions' });
    fireEvent.click(within(card).getByRole('button', { name: 'About Your subscriptions' }));
    expect(screen.getByRole('dialog', { name: 'About Your subscriptions' })).toHaveTextContent(
      /encrypted/,
    );
    expect(within(card).getByText('Codex · your ChatGPT plan')).toBeInTheDocument();
    fireEvent.click(
      within(card).getByRole('button', { name: 'Forget your ChatGPT sign-in for Codex' }),
    );

    await waitFor(() =>
      expect(within(card).queryByText('Codex · your ChatGPT plan')).not.toBeInTheDocument(),
    );
    expect(forgetKeptSignIn).toHaveBeenCalledExactlyOnceWith('codex');
    expect(within(card).getByText('Grok Build · your Grok plan')).toBeInTheDocument();
    expect(within(card).queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps listing a sign-in it could not forget, and says so', async () => {
    vi.mocked(getSubscriptionState).mockResolvedValue({ kept: [codex], snapshots: [] });
    vi.mocked(forgetKeptSignIn).mockRejectedValue(new Error('unavailable'));
    render(<KeptSignInsCard />);

    const forget = await screen.findByRole('button', {
      name: 'Forget your ChatGPT sign-in for Codex',
    });
    fireEvent.click(forget);

    expect(await screen.findByRole('alert')).toHaveTextContent('could not be forgotten');
    expect(screen.getByText('Codex · your ChatGPT plan')).toBeInTheDocument();
    expectReady(forget);
  });

  it('forgets one from the list as it is by then', async () => {
    subscriptionState.keep('alice', { kept: [codex], snapshots: [] });
    const list = deferred<SubscriptionState>();
    const forgotten = deferred();
    vi.mocked(getSubscriptionState).mockReturnValue(list.promise);
    vi.mocked(forgetKeptSignIn).mockReturnValue(forgotten.promise);
    render(<KeptSignInsCard />);
    fireEvent.click(screen.getByRole('button', { name: 'Forget your ChatGPT sign-in for Codex' }));
    await act(async () => list.resolve({ kept: [codex, grok], snapshots: [] }));
    await act(async () => forgotten.resolve());
    expect(screen.queryByText('Codex · your ChatGPT plan')).not.toBeInTheDocument();
    expect(screen.getByText('Grok Build · your Grok plan')).toBeInTheDocument();
    expect(subscriptionState.last('alice')).toEqual({ kept: [grok], snapshots: [] });
  });

  it('is not there when nothing is kept', async () => {
    vi.mocked(getSubscriptionState).mockResolvedValue({ kept: [], snapshots: [] });
    const { container } = render(<KeptSignInsCard />);
    await act(async () => {});
    expect(getSubscriptionState).toHaveBeenCalledOnce();
    expect(container).toBeEmptyDOMElement();
  });

  it('is not there when the list cannot be read', async () => {
    vi.mocked(getSubscriptionState).mockRejectedValue(new Error('unavailable'));
    const { container } = render(<KeptSignInsCard />);
    await act(async () => {});
    expect(getSubscriptionState).toHaveBeenCalledOnce();
    expect(container).toBeEmptyDOMElement();
  });

  it('lists offered subscriptions with Sign in for keepable agents and Per-task sign-in for others', async () => {
    vi.mocked(getSubscriptionState).mockResolvedValue({ kept: [], snapshots: [] });
    render(
      <KeptSignInsCard
        config={
          {
            kept_sign_in_runtimes: ['grok'],
            subscription_sources: [
              {
                id: 'sub_grok',
                name: 'Grok',
                agent: 'Grok Build',
                models: ['grok-4.7'],
                model_runtimes: { 'grok-4.7': ['grok'] },
                model_efforts: {},
              },
              {
                id: 'sub_claude-code',
                name: 'Claude',
                agent: 'Claude Code',
                models: ['opus'],
                model_runtimes: { opus: ['claude-code'] },
                model_efforts: {},
              },
            ],
          } as never
        }
      />,
    );

    const card = await screen.findByRole('region', { name: 'Your subscriptions' });
    expect(within(card).getByRole('button', { name: 'Sign in to Grok' })).toBeVisible();
    expect(within(card).getByText('Per-task sign-in')).toBeVisible();
  });

  it('keeps showing the empty-kept status after forgetting the last sign-in triggers a reread', async () => {
    vi.mocked(getSubscriptionState)
      .mockResolvedValueOnce({ kept: [codex], snapshots: [] })
      .mockResolvedValueOnce({ kept: [], snapshots: [] });
    vi.mocked(forgetKeptSignIn).mockImplementation(async () => {
      notifyKeptSignInsChanged();
    });
    render(<KeptSignInsCard />);

    const card = await screen.findByRole('region', { name: 'Your subscriptions' });
    fireEvent.click(
      within(card).getByRole('button', { name: 'Forget your ChatGPT sign-in for Codex' }),
    );

    await waitFor(() => expect(getSubscriptionState).toHaveBeenCalledTimes(2));
    expect(screen.getByRole('region', { name: 'Your subscriptions' })).toHaveTextContent(
      'No sign-ins are kept for your tasks now.',
    );
  });

  it('shows plan tier, account label, and quota bars from passive snapshots, and drops snapshot on forget', async () => {
    const futureReset = new Date(Date.now() + 2 * 60 * 60_000 + 14 * 60_000).toISOString();
    const snapshots: SubscriptionSnapshot[] = [
      {
        runtime: 'codex',
        account_label: 'alice@example.com',
        plan_tier: 'Pro',
        updated_at: new Date(Date.now() - 3 * 60_000).toISOString(),
        windows: [
          {
            id: '5h',
            label: '5h',
            used_percent: 28,
            resets_at: futureReset,
            status: 'allowed',
          },
        ],
      },
      {
        runtime: 'claude-code',
        account_label: null,
        plan_tier: 'Max',
        updated_at: new Date(Date.now() - 60_000).toISOString(),
        windows: [
          {
            id: '5h',
            label: '5h',
            used_percent: 88,
            resets_at: futureReset,
            status: 'warning',
          },
        ],
      },
    ];
    vi.mocked(getSubscriptionState).mockResolvedValue({ kept: [codex], snapshots });

    render(
      <KeptSignInsCard
        config={
          {
            kept_sign_in_runtimes: ['codex'],
            subscription_sources: [
              {
                id: 'sub_codex',
                name: 'ChatGPT',
                agent: 'Codex',
                models: ['gpt-6'],
                model_runtimes: { 'gpt-6': ['codex'] },
                model_efforts: {},
              },
              {
                id: 'sub_claude-code',
                name: 'Claude',
                agent: 'Claude Code',
                models: ['opus'],
                model_runtimes: { opus: ['claude-code'] },
                model_efforts: {},
              },
            ],
          } as never
        }
      />,
    );

    const card = await screen.findByRole('region', { name: 'Your subscriptions' });
    const summary = await within(card).findByRole('button', { name: /Codex · ChatGPT Pro/ });
    expect(summary).toHaveTextContent('72% left');
    expect(within(card).queryByText('alice@example.com')).toBeNull();
    expect(within(card).queryByText('12% left')).toBeNull();
    expect(within(card).queryByRole('progressbar')).toBeNull();
    fireEvent.click(summary);
    expect(within(card).getByText('alice@example.com')).toBeVisible();
    expect(
      within(card).getByRole('progressbar', { name: '5h quota: 72% remaining' }),
    ).toBeVisible();
    fireEvent.click(within(card).getByRole('button', { name: /Claude Code/ }));
    expect(within(card).getByText('Last task only · Claude Max')).toBeVisible();
    expect(within(card).getByText('12% left')).toBeVisible();

    fireEvent.click(
      within(card).getByRole('button', { name: 'Forget your ChatGPT sign-in for Codex' }),
    );
    await waitFor(() => expect(within(card).queryByText('alice@example.com')).toBeNull());
    expect(within(card).getByRole('button', { name: 'Sign in to ChatGPT' })).toHaveFocus();
    expect(within(card).getByText('12% left')).toBeVisible();
  });

  it('shows a first-task quota hint when signed in without quota windows yet', async () => {
    vi.mocked(getSubscriptionState).mockResolvedValue({
      kept: [codex],
      snapshots: [
        {
          runtime: 'codex',
          account_label: 'alice@example.com',
          plan_tier: 'Pro',
          updated_at: new Date().toISOString(),
          windows: [],
        },
      ],
    });
    render(
      <KeptSignInsCard
        config={
          {
            kept_sign_in_runtimes: ['codex'],
            subscription_sources: [
              {
                id: 'sub_codex',
                name: 'ChatGPT',
                agent: 'Codex',
                models: ['gpt-6'],
                model_runtimes: { 'gpt-6': ['codex'] },
                model_efforts: {},
              },
            ],
          } as never
        }
      />,
    );

    const card = await screen.findByRole('region', { name: 'Your subscriptions' });
    fireEvent.click(await within(card).findByRole('button', { name: /Codex · ChatGPT Pro/ }));
    expect(within(card).getByText(/Quota appears here when a task reports it/)).toBeVisible();
  });
});
