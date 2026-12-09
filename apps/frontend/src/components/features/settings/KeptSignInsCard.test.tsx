// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { forgetKeptSignIn, listKeptSignIns, type KeptSignIn } from '@/lib/api/subscriptionLogins';

import { KeptSignInsCard } from './KeptSignInsCard';

vi.mock('@/lib/api/subscriptionLogins', () => ({
  listKeptSignIns: vi.fn(),
  forgetKeptSignIn: vi.fn(),
}));

const codex: KeptSignIn = {
  runtime: 'codex',
  agent: 'Codex',
  account: 'ChatGPT',
  kept_at: '2026-12-09T00:00:00Z',
};
const grok: KeptSignIn = {
  runtime: 'grok',
  agent: 'Grok Build',
  account: 'Grok',
  kept_at: '2026-12-09T00:00:00Z',
};

beforeEach(() => {
  vi.mocked(listKeptSignIns).mockReset();
  vi.mocked(forgetKeptSignIn).mockReset().mockResolvedValue();
});
afterEach(() => cleanup());

describe('the sign-ins kept for an owner’s chats, in Settings', () => {
  it('lists each agent and account, and forgets the one asked', async () => {
    vi.mocked(listKeptSignIns).mockResolvedValue([codex, grok]);
    render(<KeptSignInsCard />);

    const card = await screen.findByRole('region', { name: 'Sign-ins kept for your chats' });
    expect(card).toHaveTextContent(/encrypted/);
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
    vi.mocked(listKeptSignIns).mockResolvedValue([codex]);
    vi.mocked(forgetKeptSignIn).mockRejectedValue(new Error('unavailable'));
    render(<KeptSignInsCard />);

    const forget = await screen.findByRole('button', {
      name: 'Forget your ChatGPT sign-in for Codex',
    });
    fireEvent.click(forget);

    expect(await screen.findByRole('alert')).toHaveTextContent('could not be forgotten');
    expect(screen.getByText('Codex · your ChatGPT plan')).toBeInTheDocument();
    expect(forget).toBeEnabled();
  });

  it('is not there when nothing is kept', async () => {
    vi.mocked(listKeptSignIns).mockResolvedValue([]);
    const { container } = render(<KeptSignInsCard />);
    await act(async () => {});
    expect(listKeptSignIns).toHaveBeenCalledOnce();
    expect(container).toBeEmptyDOMElement();
  });

  it('is not there when the list cannot be read', async () => {
    vi.mocked(listKeptSignIns).mockRejectedValue(new Error('unavailable'));
    const { container } = render(<KeptSignInsCard />);
    await act(async () => {});
    expect(listKeptSignIns).toHaveBeenCalledOnce();
    expect(container).toBeEmptyDOMElement();
  });
});
