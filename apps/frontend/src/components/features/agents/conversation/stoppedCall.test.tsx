// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { stepResult, stepRow, stepToggle, workLine } from '@/test/chatSteps';
import { displayEvents } from '../adapt/transcriptFold';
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

function stored(id: number, event_type: string, payload: Record<string, unknown>) {
  return { id, attempt_id: 1, seq: id, event_type, payload, created_at: null } as AgentJobEventApi;
}

/** A turn that ran the linter, which failed, then the tests, which the owner stopped. */
const LOG = [
  stored(1, 'tool_use', { id: 'lint', name: 'Bash', input: { command: 'npm run lint' } }),
  stored(2, 'tool_result', {
    tool_use_id: 'lint',
    content: 'Exit code 1\n2 errors',
    is_error: true,
  }),
  stored(3, 'tool_use', { id: 'test', name: 'Bash', input: { command: 'npm test' } }),
  stored(4, 'tool_result', {
    tool_use_id: 'test',
    content: NOTICE,
    is_error: true,
    native_tool_status: 'cancelled',
  }),
  stored(5, 'lifecycle', { phase: 'cancelled_by_owner' }),
];

function renderLog(
  presentation: TranscriptPresentation,
  log: AgentJobEventApi[] = LOG,
  job = STOPPED_JOB,
) {
  const events = displayEvents(log, job);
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
    renderLog('standard', [
      stored(1, 'tool_use', { id: 'tail', name: 'Bash', input: { command: 'tail -f log' } }),
      stored(2, 'tool_result', {
        tool_use_id: 'tail',
        content: 'line 1\nline 2',
        native_tool_status: 'cancelled',
      }),
    ]);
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
    renderLog('standard', [
      stored(1, 'tool_use', {
        id: 'review',
        name: 'Agent',
        input: { description: 'Review the change', prompt: 'Review it.' },
      }),
      stored(2, 'tool_result', {
        tool_use_id: 'review',
        content: '[Request interrupted by user for tool use]',
        is_error: true,
        native_tool_status: 'cancelled',
      }),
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
