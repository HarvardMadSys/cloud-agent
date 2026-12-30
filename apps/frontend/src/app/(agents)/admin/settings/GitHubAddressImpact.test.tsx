// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { getGitHubTokens } from '@/lib/api/accountAdmin';
import { appQueryClient } from '@/lib/query/appQueryClient';

import { GitHubAddressConsequence } from './GitHubAddressImpact';

vi.mock('@/lib/api/accountAdmin', () => ({ getGitHubTokens: vi.fn() }));
vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'admin-a' }));

const tokens = vi.mocked(getGitHubTokens);
const DEFAULT = 'https://api.github.com';
const PROXY = 'https://github-proxy.example.org';
const OTHER = 'https://other-proxy.example.org';

afterEach(() => {
  cleanup();
  appQueryClient.clear();
  tokens.mockReset();
});

const consequence = (from: string, after: string, onCounted: () => void) => (
  <GitHubAddressConsequence
    change={{ from, to: after, definition: { key: 'github_api_url' } } as never}
    after={after}
    onCounted={onCounted}
  />
);

function change(after: string) {
  const onCounted = vi.fn();
  render(consequence(DEFAULT, after, onCounted));
  return onCounted;
}

it.each([
  [12, '12 users have to connect GitHub again, unless they connected at this address before.'],
  [1, '1 user has to connect GitHub again, unless they connected at this address before.'],
  [0, 'No user has connected GitHub, so nobody has to connect again.'],
])('says of %s users with a token what a new address asks of them', async (users, sentence) => {
  tokens.mockResolvedValue({ users });
  const onCounted = change(PROXY);
  expect(screen.getByRole('status')).toHaveTextContent('Counting users');
  expect(onCounted).not.toHaveBeenCalled();
  expect(await screen.findByText(sentence)).toBeInTheDocument();
  expect(onCounted).toHaveBeenCalled();
});

it('says that the count failed, and holds the review no longer', async () => {
  tokens.mockRejectedValue(new Error('Service unavailable'));
  const onCounted = change(PROXY);
  const failed = 'Could not count the users who connected GitHub: Service unavailable';
  expect(await screen.findByText(failed)).toBeInTheDocument();
  expect(onCounted).toHaveBeenCalled();
});

it('counts nobody where the same address is written another way', async () => {
  const onCounted = change('https://API.github.com:443/');
  expect(screen.getByText(/The address stays the same/)).toBeInTheDocument();
  await waitFor(() => expect(onCounted).toHaveBeenCalled());
  expect(tokens).not.toHaveBeenCalled();
});

it.each([
  ['the old address', OTHER, PROXY],
  ['the new address', DEFAULT, OTHER],
])('counts again for the review where %s is another one', async (_, from, after) => {
  tokens.mockResolvedValue({ users: 12 });
  const onCounted = vi.fn();
  const { rerender } = render(consequence(DEFAULT, PROXY, onCounted));
  await waitFor(() => expect(onCounted).toHaveBeenCalledTimes(1));
  rerender(consequence(from, after, onCounted));
  expect(onCounted).toHaveBeenCalledTimes(2);
});
