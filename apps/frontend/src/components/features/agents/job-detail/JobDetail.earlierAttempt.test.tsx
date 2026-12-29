// @vitest-environment jsdom
import '@/test/jobDetailPage';
import { displayJob } from '@/test/displayJob';
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it } from 'vitest';

import { transcriptPresentationDefaultKey } from '@/components/features/agents/conversation/transcriptPresentation';
import { JobDetail } from './JobDetail';
import type { AgentEvent } from '@/components/features/agents/types';

const failedCall = (attemptNo: number, command: string): AgentEvent => ({
  kind: 'tool_use',
  tool: 'Bash',
  detail: command,
  input: { command },
  resultState: 'failed',
  outputIsError: true,
  output: ['out'],
  attemptNo,
});

beforeEach(() => {
  localStorage.setItem(transcriptPresentationDefaultKey('alice'), 'compact');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

it('says recovered only of the attempt that completed, not of one it replaced', () => {
  render(
    <JobDetail
      userId="alice"
      job={displayJob({
        id: 'job-1',
        state: 'done',
        currentAttemptNo: 2,
        attempts: [
          { no: 1, status: 'superseded' },
          { no: 2, status: 'finished' },
        ],
        events: [
          failedCall(1, 'make lint'),
          failedCall(2, 'make test'),
          { kind: 'message', text: 'Final answer', attemptNo: 2 },
        ],
      })}
    />,
  );
  expect(screen.getByRole('button', { name: '1 step, 1 failed and recovered' })).toBeVisible();

  fireEvent.click(screen.getByText('Execution history (2)'));
  fireEvent.click(screen.getByRole('button', { name: '1 · superseded' }));
  expect(screen.getByRole('button', { name: '1 step, 1 failed' })).toBeVisible();
});
