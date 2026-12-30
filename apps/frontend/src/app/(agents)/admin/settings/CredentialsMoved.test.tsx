// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { getGitHubTokens } from '@/lib/api/accountAdmin';
import { getComputeConnections } from '@/lib/api/compute';
import { deferred } from '@/test/deferred';

import { emptyAdminAnswers } from '../adminKept';
import { connections } from '../hosts/computeTestFixtures';
import { CloudLabAccountsMoved, GitHubTokensMoved } from './CredentialsMoved';

vi.mock('@/lib/api/accountAdmin', () => ({ getGitHubTokens: vi.fn() }));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeConnections: vi.fn(),
}));
afterEach(() => {
  cleanup();
  emptyAdminAnswers();
  vi.resetAllMocks();
});

const said = () => screen.getByRole('status');
const change = {
  document: 'compute',
  key: 'compute.cloudlab_api_url',
  from: '',
  to: 'https://cloud.example.edu',
  revision: 3,
};
const props = { change, after: change.to };
const accounts = (...providers: string[]) =>
  vi.mocked(getComputeConnections).mockResolvedValue({
    connections: providers.map((provider_id, index) => ({
      ...connections[0],
      id: `account-${index}`,
      provider_id,
    })),
  });

describe('CredentialsMoved', () => {
  it('names the CloudLab accounts, and no other account or key', async () => {
    const onCounted = vi.fn();
    accounts('cloudlab', 'chameleon', 'existing_ssh', 'cloudlab');
    render(<CloudLabAccountsMoved {...props} onCounted={onCounted} />);
    await waitFor(() =>
      expect(said()).toHaveTextContent(
        '2 CloudLab accounts need their tokens again, unless they were entered for this address.',
      ),
    );
    expect(said()).not.toHaveClass('text-secondary');
    expect(onCounted).toHaveBeenCalledOnce();
  });

  it('says one, and none without the colour of a warning', async () => {
    accounts('cloudlab');
    const { unmount } = render(<CloudLabAccountsMoved {...props} onCounted={vi.fn()} />);
    await waitFor(() =>
      expect(said()).toHaveTextContent(
        '1 CloudLab account needs its token again, unless it was entered for this address.',
      ),
    );
    unmount();
    accounts('chameleon');
    render(<CloudLabAccountsMoved {...props} onCounted={vi.fn()} />);
    await waitFor(() =>
      expect(said()).toHaveTextContent(
        'No CloudLab account is saved, so none needs its token again.',
      ),
    );
    expect(said()).toHaveClass('text-secondary');
  });

  it('holds Save until the users with a GitHub token are counted', async () => {
    const onCounted = vi.fn();
    const answer = deferred<{ users: number }>();
    vi.mocked(getGitHubTokens).mockReturnValue(answer.promise);
    render(<GitHubTokensMoved {...props} onCounted={onCounted} />);
    expect(said()).toHaveTextContent('Counting users');
    expect(onCounted).not.toHaveBeenCalled();
    answer.resolve({ users: 12 });
    await waitFor(() =>
      expect(said()).toHaveTextContent(
        '12 users have to connect GitHub again, unless they connected at this address before.',
      ),
    );
    expect(onCounted).toHaveBeenCalledOnce();
  });

  it('says that it could not count, and lets the change be saved', async () => {
    const onCounted = vi.fn();
    vi.mocked(getGitHubTokens).mockRejectedValue(new Error('no answer'));
    render(<GitHubTokensMoved {...props} onCounted={onCounted} />);
    await waitFor(() =>
      expect(said()).toHaveTextContent('Could not count the users who connected GitHub: no answer'),
    );
    expect(onCounted).toHaveBeenCalledOnce();
  });

  it.each([
    [1, '1 user has to connect GitHub again, unless they connected at this address before.'],
    [0, 'No user has connected GitHub, so nobody has to connect again.'],
  ])('says of %s users with a token what a new address asks of them', async (users, sentence) => {
    vi.mocked(getGitHubTokens).mockResolvedValue({ users });
    render(<GitHubTokensMoved {...props} onCounted={vi.fn()} />);
    expect(await screen.findByText(sentence)).toBeInTheDocument();
  });

  it('counts nobody where the same address is written another way', async () => {
    const onCounted = vi.fn();
    const same = { ...change, from: 'https://api.github.com' };
    const after = 'https://API.github.com:443/';
    render(<GitHubTokensMoved change={same} after={after} onCounted={onCounted} />);
    expect(said()).toHaveTextContent('The address stays the same');
    expect(onCounted).toHaveBeenCalledOnce();
    expect(getGitHubTokens).not.toHaveBeenCalled();
  });

  it('counts again once the address was changed by somebody else during the review', async () => {
    const onCounted = vi.fn();
    vi.mocked(getGitHubTokens).mockResolvedValue({ users: 12 });
    const { rerender } = render(<GitHubTokensMoved {...props} onCounted={onCounted} />);
    await waitFor(() => expect(onCounted).toHaveBeenCalledOnce());
    const later = { ...change, from: 'https://proxy.example.edu' };
    rerender(<GitHubTokensMoved change={later} after={change.to} onCounted={onCounted} />);
    expect(said()).toHaveTextContent('Counting users');
    await waitFor(() => expect(onCounted).toHaveBeenCalledTimes(2));
    expect(said()).toHaveTextContent('12 users have to connect GitHub again');
  });
});
