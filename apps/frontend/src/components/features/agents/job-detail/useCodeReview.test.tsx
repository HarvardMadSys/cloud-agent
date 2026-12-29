// @vitest-environment jsdom

import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AgentJob } from '../types';
import { useCodeReview } from './useCodeReview';
// Loaded on first use: here before the first test, so that no wait includes it.
import '../conversation/reviewPrompt';

const PROMPT = '../conversation/reviewPrompt';
const project = {
  threadId: 'athr_1',
  repo: ':project:aproj_1234567890abcdef',
  projectName: 'Checkout Stack',
  repositories: [],
  branch: 'agent/athr_1',
  baseSha: '',
} as unknown as AgentJob;

function review(job: AgentJob) {
  const onError = vi.fn();
  const first = vi.fn((prompt?: string) => prompt !== undefined);
  const view = renderHook(({ open }) => useCodeReview({ job, threadJobs: [], open, onError }), {
    initialProps: { open: first },
  });
  return { ...view, onError, first };
}

afterEach(() => {
  vi.doUnmock(PROMPT);
  vi.resetModules();
});

describe('useCodeReview', () => {
  it('downloads the prompt once and opens it in the tabs of that moment', async () => {
    const { result, first, rerender } = review(project);

    act(() => {
      result.current();
      result.current();
    });
    const later = vi.fn(() => true);
    rerender({ open: later });

    await waitFor(() => expect(later).toHaveBeenCalledOnce());
    expect(later).toHaveBeenCalledWith(expect.stringContaining('the project Checkout Stack'));
    expect(first).not.toHaveBeenCalledWith(expect.any(String));
  });

  it('shows the review that the turn already has without a download', () => {
    vi.doMock(PROMPT, () => Promise.reject(new Error('Loading chunk failed')));
    const { result, first, onError } = review(project);
    first.mockReturnValue(true);

    act(() => result.current());

    expect(first).toHaveBeenCalledExactlyOnceWith();
    expect(onError).not.toHaveBeenCalled();
  });

  it('says that the review did not start, and starts it on the next press', async () => {
    vi.doMock(PROMPT, () => Promise.reject(new Error('Loading chunk failed')));
    const { result, first, onError } = review(project);
    await act(async () => result.current());
    await waitFor(() =>
      expect(onError).toHaveBeenLastCalledWith('Could not start the review. Try again.'),
    );
    expect(first).not.toHaveBeenCalledWith(expect.any(String));

    vi.doUnmock(PROMPT);
    vi.resetModules();
    await import('../conversation/reviewPrompt');
    await act(async () => result.current());

    await waitFor(() => expect(first).toHaveBeenLastCalledWith(expect.any(String)));
    expect(onError).toHaveBeenLastCalledWith(null);
  });
});
