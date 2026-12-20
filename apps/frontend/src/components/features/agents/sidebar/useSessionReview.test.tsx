// @vitest-environment jsdom
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { listThreadQuestions, type AgentQuestionsApi } from '@/lib/api/questions';
import { resetAgentPush } from '../agentPush';
import { QUESTION_BACKGROUND_POLL_MS, QUESTION_POLL_MS } from '../conversation/useNativeQuestions';
import { useSessionReview } from './useSessionReview';

vi.mock('@/lib/api/questions', () => ({
  listThreadQuestions: vi.fn(),
  answerThreadQuestion: vi.fn(),
}));

type ReviewJob = Parameters<typeof useSessionReview>[0];
const job: ReviewJob = {
  id: 'job-1',
  threadId: 'thread-1',
  state: 'running',
  currentAttemptId: 1,
};
const questions = vi.mocked(listThreadQuestions);

function questionSnapshot(overrides: Partial<AgentQuestionsApi> = {}): AgentQuestionsApi {
  return {
    job_id: 'job-1',
    attempt_id: 1,
    questions: [{ request_id: 'question-1', questions: [] }],
    ...overrides,
  };
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}
function App({ currentJob = job }: { currentJob?: ReviewJob }) {
  return <span data-testid="review">{useSessionReview(currentJob) ?? 'none'}</span>;
}
function expectReview(expected: 'question' | 'none') {
  expect(screen.getByTestId('review').textContent).toBe(expected);
}

beforeEach(() => {
  vi.useFakeTimers();
  questions.mockReset().mockResolvedValue(questionSnapshot({ questions: [] }));
});
afterEach(() => {
  cleanup();
  resetAgentPush();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

describe('session human review markers', () => {
  it('marks native questions and clears the marker when the request is answered elsewhere', async () => {
    questions
      .mockResolvedValueOnce(questionSnapshot())
      .mockResolvedValue(questionSnapshot({ questions: [] }));
    await act(async () => render(<App />));
    expectReview('question');
    // A row is not the conversation on screen, so it does not read at that pace.
    await act(async () => vi.advanceTimersByTimeAsync(QUESTION_POLL_MS));
    expect(questions).toHaveBeenCalledOnce();
    expectReview('question');
    await act(async () =>
      vi.advanceTimersByTimeAsync(QUESTION_BACKGROUND_POLL_MS - QUESTION_POLL_MS),
    );
    expect(questions).toHaveBeenCalledTimes(2);
    expectReview('none');
  });

  it.each([{ job_id: 'old-job' }, { attempt_id: 0 }])(
    'ignores a native question from a different live generation: %j',
    async (generation) => {
      questions.mockResolvedValue(questionSnapshot(generation));
      await act(async () => render(<App />));
      expectReview('none');
    },
  );

  it('clears a question immediately when the attempt changes and ignores its delayed poll', async () => {
    const oldPoll = deferred<AgentQuestionsApi>();
    questions
      .mockResolvedValueOnce(questionSnapshot())
      .mockReturnValueOnce(oldPoll.promise)
      .mockResolvedValue(questionSnapshot({ attempt_id: 2, questions: [] }));
    let view!: ReturnType<typeof render>;
    await act(async () => {
      view = render(<App />);
    });
    expectReview('question');
    await act(async () => vi.advanceTimersByTimeAsync(QUESTION_BACKGROUND_POLL_MS));
    view.rerender(<App currentJob={{ ...job, currentAttemptId: 2 }} />);
    expectReview('none');
    await act(async () => oldPoll.resolve(questionSnapshot()));
    expectReview('none');
  });

  it.each([
    // Any state but running stops input (a finished one and one not yet
    // started), as does a cancel request.
    { state: 'done' as const },
    { state: 'queued' as const },
    { cancelRequested: true },
  ])('clears review when the live attempt stops accepting input: %j', async (transition) => {
    questions.mockResolvedValue(questionSnapshot());
    let view!: ReturnType<typeof render>;
    await act(async () => {
      view = render(<App />);
    });
    expectReview('question');
    view.rerender(<App currentJob={{ ...job, ...transition }} />);
    expectReview('none');
    questions.mockClear();
    await act(async () => vi.advanceTimersByTimeAsync(QUESTION_BACKGROUND_POLL_MS * 2));
    expect(questions).not.toHaveBeenCalled();
    expectReview('none');
  });

  it.each([null, undefined])(
    'does not mark review without a current attempt: %s',
    async (attemptId) => {
      questions.mockResolvedValue(questionSnapshot());
      await act(async () => render(<App currentJob={{ ...job, currentAttemptId: attemptId }} />));
      expectReview('none');
      expect(questions).not.toHaveBeenCalled();
    },
  );
});
