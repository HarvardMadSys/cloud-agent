// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { ToldSpan } from '@/lib/trajectory/spans';
import { RUNNING_JOB } from '@/test/agentJobs';
import { stepResult, stepRow, stepToggle, workLine } from '@/test/chatSteps';
import { attemptLog, call, happened } from '@/test/trajectories';
import { turnRows } from '../adapt/turnRows';
import { EventList } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';

const jobId = 'ajob_1';
const STOPPED_JOB: AgentJobApi = {
  ...RUNNING_JOB,
  state: 'cancelled',
  cancel_requested: true,
  current_attempt_id: 1,
};
/** What Claude Code 2.1.353 tells the model about a call stopped while it ran. */
const NOTICE =
  "The user doesn't want to proceed with this tool use. The tool use was rejected (eg. if it " +
  'was a file edit, the new_string was NOT written to the file). STOP what you are doing and ' +
  'wait for the user to tell you how to proceed. Correction to the text above: this call was ' +
  'stopped while running, not refused before it ran.';

/** How a stopped call is recorded, and that a runtime's notice is no output of it. */
const STOPPED: Partial<ToldSpan> = { state: 'stopped', facts: { status: 'cancelled' } };
const NOTICED: Partial<ToldSpan> = { ...STOPPED, data: { is_error: true } };

/** A turn that ran the linter, which failed, then the tests, which the owner stopped. */
const LOG = [
  call('Bash', { command: 'npm run lint' }, 'Exit code 1\n2 errors', { state: 'failed' }),
  call('Bash', { command: 'npm test' }, NOTICE, NOTICED),
  happened('cancelled_by_owner'),
];

function renderLog(presentation: TranscriptPresentation, log = LOG, job = STOPPED_JOB) {
  const events = turnRows([attemptLog(log)], job);
  render(<EventList {...{ events, jobId, presentation }} />);
}

const RED = /rose|red-\d|status-error/;

/** The call's row, open: out of Compact's line, and by a press where the level leaves it closed. */
function openRow(title: string, presentation: TranscriptPresentation): HTMLElement {
  if (presentation === 'compact') fireEvent.click(workLine(/^\d steps?/));
  if (presentation !== 'detailed') fireEvent.click(stepToggle(title));
  return stepRow(title);
}

afterEach(cleanup);

describe('a call the owner stopped', () => {
  it.each(['standard', 'compact', 'detailed'] as const)(
    'reads Stopped by you in %s, with neither red nor the message to the agent',
    (presentation) => {
      renderLog(presentation);
      const row = openRow('Run npm test', presentation);

      expect(stepResult('Run npm test')).toHaveTextContent(/^Stopped by you$/);
      expect(row).not.toHaveTextContent('Call failed');
      expect(
        within(row).getByText('No output was recorded before the call stopped.'),
      ).toBeVisible();
      expect(screen.queryByText(/doesn't want to proceed/)).not.toBeInTheDocument();
      expect(row.innerHTML).not.toMatch(RED);
    },
  );

  it('shows what a stopped call returned when that is its own output', () => {
    // Codex records an interrupted call's own result, which is no error.
    renderLog('standard', [call('Bash', { command: 'tail -f log' }, 'line 1\nline 2', STOPPED)]);
    const row = openRow('Run tail -f log', 'standard');

    expect(stepResult('Run tail -f log')).toHaveTextContent('Stopped by you');
    expect(within(row).getByText(/line 1/)).toBeVisible();
    expect(row.innerHTML).not.toMatch(RED);
  });

  it('says Cancelled, not Stopped by you, when the owner did not stop the run', () => {
    renderLog('standard', LOG, { ...STOPPED_JOB, state: 'failed', cancel_requested: false });

    // Whoever stopped it, the message is the model's.
    const row = openRow('Run npm test', 'standard');
    expect(stepResult('Run npm test')).toHaveTextContent(/^Cancelled$/);
    expect(within(row).getByText('No output was recorded before the call stopped.')).toBeVisible();
    expect(screen.queryByText(/doesn't want to proceed/)).not.toBeInTheDocument();
  });

  it('keeps a stopped subagent call’s message out of what the subagent returned', () => {
    const review = { description: 'Review the change', prompt: 'Review it.' };
    renderLog('standard', [
      call('Agent', review, '[Request interrupted by user for tool use]', NOTICED),
    ]);

    expect(screen.getAllByText('Stopped by you').length).toBeGreaterThan(0);
    expect(screen.queryByText(/Request interrupted/)).not.toBeInTheDocument();
    expect(screen.queryByText('Call failed')).not.toBeInTheDocument();
  });
});

describe('a call that failed', () => {
  it.each(['standard', 'compact', 'detailed'] as const)(
    'stays red with its output in %s',
    (presentation) => {
      renderLog(presentation);
      const row = openRow('Run npm run lint', presentation);

      expect(stepToggle('Run npm run lint')).toHaveTextContent('Call failed');
      expect(stepResult('Run npm run lint')).toHaveClass('text-status-error');
      expect(within(row).getByRole('group', { name: 'Result' })).toHaveTextContent('2 errors');
    },
  );
});
