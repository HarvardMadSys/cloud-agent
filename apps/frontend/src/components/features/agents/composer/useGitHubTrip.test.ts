// @vitest-environment jsdom
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('../githubAccess', () => ({
  githubAccessUrl: async () => 'https://github.com/login/oauth/authorize?state=c',
  leaveFor: vi.fn(),
}));

import { leaveFor } from '../githubAccess';
import { useGitHubTrip } from './useGitHubTrip';

afterEach(cleanup);

// GitHub's own pages do not always send the browser back, and Back shows this page as it was left.
it('can be taken again after Back returns from GitHub', async () => {
  const { result } = renderHook(() =>
    useGitHubTrip({
      temporary: false,
      returnDraft: {
        task: '',
        repo: '',
        runtime: '',
        chosenModel: '',
        chosenModelConnectionId: '',
      },
      saveDraft: vi.fn(),
      repositoryDraft: () => '',
      setError: vi.fn(),
      t: (key) => key,
    }),
  );
  await act(async () => void result.current.goToGitHub('manage'));
  expect(leaveFor).toHaveBeenCalledOnce();
  expect(result.current.leaving).toBe('manage');

  await act(async () => void window.dispatchEvent(new Event('pageshow')));
  expect(result.current.leaving).toBeNull();
});
