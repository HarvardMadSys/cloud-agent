// @vitest-environment jsdom
import { expectReady } from '@/test/heldRequest';
import { answerQueue, did } from '@/test/jobDetailPage';
import { deferred } from '@/test/deferred';
import { trajectoryLink } from '@/test/chatSteps';
import { displayJob } from '@/test/displayJob';
import { waitingBody } from '@/test/connectionConfig';
import { call, text } from '@/test/trajectories';
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig } from '@/lib/api/agents';
import { submitThreadMessage } from '@/lib/api/pendingMessages';
import { rewritePrompt, type RewritePromptResult } from '@/lib/api/promptRewrite';
import { transcriptPresentationDefaultKey } from '@/components/features/agents/conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import '@/test/composerParts';

answerQueue('ajob_1', 'succeeded');
vi.mock('@/lib/api/promptRewrite', () => ({ rewritePrompt: vi.fn() }));

const DRAFT = 'Also cover the logout path';
const PR_URL = 'https://github.com/owner/repository/pull/7';
const OPTIMIZED = 'Extend the fix to the logout path.\n\n- Add a test for logging out twice.';

const JOB = displayJob({
  title: 'Fix the login bug',
  prompt: 'Fix the login bug',
});

function followUp() {
  return screen.getByLabelText('Add a follow-up');
}

function sendButton() {
  return screen.getByRole('button', { name: 'Send' });
}

function preview() {
  return screen.queryByRole('region', { name: 'Improved prompt' });
}

async function optimizeDraft({
  clarify = false,
  ...props
}: Partial<ComponentProps<typeof JobDetail>> & { clarify?: boolean } = {}) {
  render(<JobDetail job={JOB} {...props} />);
  await waitFor(() => expect(getAgentConfig).toHaveBeenCalled());
  fireEvent.change(followUp(), { target: { value: DRAFT } });
  fireEvent.click(screen.getByRole('button', { name: 'Prompt options' }));
  const trigger = await screen.findByRole('button', { name: 'Improve prompt' });
  await waitFor(() => expectReady(trigger));
  if (clarify) {
    fireEvent.click(screen.getByRole('checkbox', { name: 'Ask clarification questions first' }));
  }
  await act(async () => fireEvent.click(trigger));
}

/**
 * Watch PR pressed, with its request held open: the page is busy sending its
 * own message, and the draft stays for the owner's next one.
 */
async function startWatchingPr() {
  let finish!: (value: unknown) => void;
  vi.mocked(submitThreadMessage).mockReturnValueOnce(
    new Promise((resolve) => {
      finish = resolve;
    }) as never,
  );
  const watch = screen.getByRole('button', { name: 'Watch PR and merge' });
  await waitFor(() => expect(watch).toHaveAttribute('aria-disabled', 'false'));
  fireEvent.click(watch);
  await waitFor(() =>
    expect(submitThreadMessage).toHaveBeenCalledWith(
      'ajob_1',
      expect.objectContaining({ require_idle: true, expected_latest_job_id: 'ajob_1' }),
      expect.anything(),
    ),
  );
  return async () => act(async () => finish({ pending: null, job: { id: 'ajob_child' } }));
}

beforeEach(() => {
  vi.mocked(getAgentConfig).mockReset();
  vi.mocked(submitThreadMessage)
    .mockReset()
    .mockResolvedValue({ pending: null, job: { id: 'ajob_child' } } as never);
  vi.mocked(rewritePrompt).mockReset();
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

describe('Improve prompt in a conversation', () => {
  it('keeps Send enabled while it works, and Send sends the draft as it is', async () => {
    const request = deferred<RewritePromptResult>();
    vi.mocked(rewritePrompt).mockReturnValueOnce(request.promise);
    await optimizeDraft();
    // The button shows the work; a screen reader hears it from a status.
    expect(screen.getByRole('button', { name: 'Improving…' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    expect(screen.getByText('Improving…', { selector: '[role="status"]' })).toBeInTheDocument();
    expect(sendButton()).toBeEnabled();
    const signal = vi.mocked(rewritePrompt).mock.calls[0][1];

    fireEvent.click(sendButton());
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', waitingBody(DRAFT)),
    );
    expect(signal?.aborted).toBe(true);
    await act(async () => request.resolve({ kind: 'prompt', prompt: OPTIMIZED }));
    expect(preview()).not.toBeInTheDocument();
  });

  it('sends the improved prompt once it is used', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    await optimizeDraft();
    fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
    fireEvent.click(sendButton());
    await waitFor(() =>
      expect(submitThreadMessage).toHaveBeenCalledWith('ajob_1', waitingBody(OPTIMIZED)),
    );
    await waitFor(() => expect(followUp()).toHaveValue(''));
    expect(screen.queryByRole('button', { name: 'Revert' })).not.toBeInTheDocument();
  });

  it('keeps the result on offer while Watch PR sends its own message', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    await optimizeDraft({ job: { ...JOB, prUrl: PR_URL }, userId: 'alice' });
    expect(preview()!.textContent).toBe(OPTIMIZED);

    const finish = await startWatchingPr();
    expect(preview()!.textContent).toBe(OPTIMIZED);
    expect(followUp()).toHaveValue(DRAFT);
    await finish();
    expect(preview()!.textContent).toBe(OPTIMIZED);
    fireEvent.click(screen.getByRole('button', { name: 'Use this' }));
    expect(followUp()).toHaveValue(OPTIMIZED);
  });

  it('keeps the clarification questions and the typed answers while Watch PR sends its own message', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({
      kind: 'questions',
      questions: ['Which logout paths?', 'Should the session survive?'],
    });
    await optimizeDraft({ job: { ...JOB, prUrl: PR_URL }, userId: 'alice', clarify: true });
    fireEvent.change(screen.getByLabelText('Which logout paths?'), {
      target: { value: 'The menu and the expired token' },
    });

    const finish = await startWatchingPr();
    expect(screen.getByLabelText('Which logout paths?')).toHaveValue(
      'The menu and the expired token',
    );
    await finish();
    expect(screen.getByLabelText('Which logout paths?')).toHaveValue(
      'The menu and the expired token',
    );
    expect(screen.getByLabelText('Should the session survive?')).toBeEnabled();
    expect(followUp()).toHaveValue(DRAFT);
    expect(rewritePrompt).toHaveBeenCalledTimes(1);
  });

  it('keeps the draft on Escape in the result, with a step inspector open beside the chat', async () => {
    vi.mocked(rewritePrompt).mockResolvedValueOnce({ kind: 'prompt', prompt: OPTIMIZED });
    const page = did(JOB, [
      call('Bash', { command: 'pytest -q' }, '2 passed'),
      text('The fix is ready.'),
    ]);
    // Compact folds a finished run's calls.
    localStorage.setItem(transcriptPresentationDefaultKey('alice'), 'standard');
    await optimizeDraft({ ...page, userId: 'alice' });
    fireEvent.click(trajectoryLink('Run pytest -q'));
    await screen.findByRole('region', { name: 'Step details' });
    preview()!.focus();

    fireEvent.keyDown(preview()!, { key: 'Escape' });
    expect(preview()).not.toBeInTheDocument();
    expect(followUp()).toHaveValue(DRAFT);
    expect(followUp()).toHaveFocus();
    expect(screen.getByRole('region', { name: 'Step details' })).toBeInTheDocument();
  });
});
