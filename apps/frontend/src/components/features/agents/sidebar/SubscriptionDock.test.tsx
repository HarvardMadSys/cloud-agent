// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SubscriptionState, SubscriptionSnapshot } from '@/lib/api/subscriptionLogins';
import { getSubscriptionState } from '@/lib/api/subscriptionLogins';
import { subscriptionState } from '../subscriptionState';
import { SubscriptionDock } from './SubscriptionDock';
// Loaded on first use: here before the first test, so that no wait includes it.
import './QuotaButton';

vi.mock('@/lib/api/subscriptionLogins', () => ({ getSubscriptionState: vi.fn() }));

const snapshot: SubscriptionSnapshot = {
  runtime: 'codex',
  plan_tier: 'Pro',
  account_label: 'alice@example.com',
  updated_at: new Date().toISOString(),
  windows: [
    { id: 'weekly', label: '7d', status: 'allowed', used_percent: 46, resets_at: null },
    { id: 'hourly', label: '5h', status: 'allowed', used_percent: 28, resets_at: null },
  ],
};

const saved: SubscriptionState = {
  kept: [{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }],
  snapshots: [snapshot, { ...snapshot, runtime: 'claude-code', plan_tier: 'Max' }],
};
beforeEach(() => {
  subscriptionState.empty();
  vi.mocked(getSubscriptionState).mockReset();
});
afterEach(cleanup);

describe('subscription quota in the sidebar', () => {
  it('observes saved sign-ins without a request and hides the last task’s account', async () => {
    const { rerender } = render(<SubscriptionDock variant="sidebar" account="alice" />);
    expect(screen.queryByRole('button')).toBeNull();
    act(() => subscriptionState.keep('alice', saved));
    const trigger = await screen.findByRole('button', {
      name: /Subscription quota.*Codex.*7d.*54% left/,
    });
    expect(screen.queryByText('72% left')).toBeNull();
    fireEvent.click(trigger);
    const menu = within(screen.getByRole('menu', { name: 'Subscription quota' }));
    expect(menu.getByText('ChatGPT Pro')).toBeVisible();
    expect(menu.getAllByRole('progressbar')).toHaveLength(2);
    expect(menu.getByText('72% left')).toBeVisible();
    expect(menu.queryByText(/Max/)).toBeNull();
    expect(menu.getByRole('menuitem', { name: 'Manage subscriptions' })).toHaveAttribute(
      'href',
      '/settings/models#settings-subscriptions',
    );
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(trigger).toHaveFocus();
    fireEvent.click(trigger);
    rerender(<SubscriptionDock variant="sidebar" account="bob" />);
    expect(screen.queryByRole('menu')).toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
    rerender(<SubscriptionDock variant="sidebar" account="alice" />);
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'false');
    act(() => subscriptionState.keep('alice', { ...saved, kept: [] }));
    await waitFor(() => expect(screen.queryByRole('button')).toBeNull());
    expect(getSubscriptionState).not.toHaveBeenCalled();
  });

  it('suppresses a previous balance when a new login cannot be read', async () => {
    subscriptionState.keep('alice', saved);
    render(<SubscriptionDock variant="sidebar" account="alice" />);
    expect(await screen.findByRole('button')).toHaveTextContent('54% left');
    vi.mocked(getSubscriptionState).mockRejectedValue(new Error('Offline'));
    await act(async () => {
      await subscriptionState.reread('alice').catch(() => {});
    });
    await waitFor(() => expect(screen.queryByRole('button')).toBeNull());
  });

  it('has no balance to show before a task reports a limit', () => {
    subscriptionState.keep('alice', { ...saved, snapshots: [{ ...snapshot, windows: [] }] });
    render(<SubscriptionDock variant="sidebar" account="alice" />);
    expect(screen.queryByRole('button')).toBeNull();
  });
});
