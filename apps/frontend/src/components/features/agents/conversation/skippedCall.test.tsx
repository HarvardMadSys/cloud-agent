// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { stepResult, stepRow, stepToggle, workLine } from '@/test/chatSteps';
import { displayEvents } from '../adapt/transcriptFold';
import { EventList, EventRow } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';

// Claude Code answers an edit that would change nothing with an error result, recorded as skipped.

const jobId = 'ajob_1';
const DONE_JOB: AgentJobApi = { ...RUNNING_JOB, state: 'succeeded' };
/** What Claude Code tells the model about an edit whose two strings are the same. */
const NO_CHANGE =
  '<tool_use_error>No changes to make: old_string and new_string are exactly the same.' +
  '</tool_use_error>';

function stored(id: number, event_type: string, payload: Record<string, unknown>) {
  return { id, attempt_id: 1, seq: id, event_type, payload, created_at: null } as AgentJobEventApi;
}

/** A turn whose edit had nothing to change, then whose lint failed. */
const LOG = [
  stored(1, 'tool_use', {
    id: 'edit',
    name: 'Edit',
    input: { file_path: 'src/app.ts', old_string: 'a', new_string: 'a' },
  }),
  stored(2, 'tool_result', {
    tool_use_id: 'edit',
    content: NO_CHANGE,
    is_error: true,
    native_tool_status: 'skipped',
  }),
  stored(3, 'tool_use', { id: 'lint', name: 'Bash', input: { command: 'npm run lint' } }),
  stored(4, 'tool_result', { tool_use_id: 'lint', content: 'Exit code 1', is_error: true }),
];

function renderLog(presentation: TranscriptPresentation) {
  const events = displayEvents(LOG, DONE_JOB);
  render(<EventList {...{ events, jobId, presentation }} />);
}

afterEach(cleanup);

describe('an edit that had nothing to change', () => {
  it('folds into a skipped call that is no error', () => {
    const [edit] = displayEvents(LOG, DONE_JOB).filter((event) => event.kind === 'tool_use');
    expect(edit).toMatchObject({ resultState: 'skipped', outputIsError: false });
  });

  it.each(['standard', 'compact', 'detailed'] as const)(
    'reads Skipped on a plain row in %s, beside a failed call in red',
    (presentation) => {
      renderLog(presentation);
      if (presentation === 'compact') fireEvent.click(workLine('2 steps, 1 failed'));

      expect(stepResult('Edit app.ts')).toHaveTextContent(/^Skipped$/);
      expect(stepToggle('Edit app.ts')).not.toHaveTextContent('Call failed');
      expect(stepToggle('Edit app.ts').innerHTML).not.toMatch(/rose|amber|status-error/);

      expect(stepToggle('Run npm run lint')).toHaveTextContent('Call failed');
      expect(stepResult('Run npm run lint')).toHaveClass('text-status-error');
    },
  );

  it('shows the runtime’s answer in grey in the row’s evidence', () => {
    renderLog('detailed');
    const answer = within(stepRow('Edit app.ts')).getByText(/No changes to make/);
    expect(answer).toBeVisible();
    expect(answer.className).not.toMatch(/rose/);
  });

  it('says Skipped in grey on a result whose call was not stored', () => {
    const [result] = displayEvents([LOG[1]!], DONE_JOB);
    expect(result).toMatchObject({ kind: 'tool_result', skipped: true, isError: false });
    render(<EventRow event={result!} blockKey="result" />);
    const summary = screen.getByText(/Unmatched tool result/);

    expect(summary).toHaveTextContent('Unmatched tool result · Skipped');
    expect(summary.className).not.toMatch(/rose/);
  });
});
