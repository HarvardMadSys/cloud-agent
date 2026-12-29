// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { QUIET_MS, readAnswered, readFailed } from '@/lib/api/serverReach';
import { APIError } from '@/lib/utils/errors';

import type { AgentJob } from '../types';
import { JobMainPane } from './JobMainPane';
import type { JobDetailPanels } from './useJobDetailPanels';
import type { OpenSubagent } from './useOpenSubagent';

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function renderChat() {
  return render(
    <div className="flex flex-col">
      <JobMainPane
        panels={{ tab: 'chat', column: 'chat', subagent: null } as unknown as JobDetailPanels}
        job={{ id: 'job-1' } as AgentJob}
        threadJobs={[]}
        presentation={{ mode: 'standard' }}
        subagentView={{ openSubagent: null, subagentOfCall: null } as unknown as OpenSubagent}
        run="done"
        loading={false}
        incomplete={false}
        transcript={<p>The transcript</p>}
      />
      <textarea aria-label="Composer" />
    </div>,
  );
}

it('fills the height above the composer, as the transcript did before it was wrapped', () => {
  renderChat();
  expect(screen.getByText('The transcript').parentElement).toHaveClass(
    'flex',
    'flex-1',
    'flex-col',
  );
});

it('dims the view in place while the shell says it is reconnecting, and not the composer', () => {
  vi.useFakeTimers();
  renderChat();
  const view = screen.getByText('The transcript').parentElement!;
  expect(view).not.toHaveClass('opacity-60');

  act(() => {
    readFailed(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502', 502));
    vi.advanceTimersByTime(QUIET_MS);
  });
  expect(view).toHaveClass('opacity-60', 'motion-reduce:transition-none');
  expect(view).not.toContainElement(screen.getByRole('textbox', { name: 'Composer' }));

  act(() => readAnswered());
  expect(view).not.toHaveClass('opacity-60');
});
