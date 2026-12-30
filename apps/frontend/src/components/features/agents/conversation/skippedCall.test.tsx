// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { stepResult, stepRow, stepToggle, workLine } from '@/test/chatSteps';
import { attemptLog, call, happened } from '@/test/trajectories';
import { turnRows } from '../adapt/turnRows';
import { EventList, EventRow } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';

// Claude Code answers an edit that would change nothing with an error result, recorded as skipped.

const jobId = 'ajob_1';
/** What Claude Code tells the model about an edit whose two strings are the same. */
const NO_CHANGE =
  '<tool_use_error>No changes to make: old_string and new_string are exactly the same.' +
  '</tool_use_error>';

const answer = { output: NO_CHANGE, facts: { status: 'skipped' } } as const;

/** The rows of a turn whose edit had nothing to change, then whose lint failed. */
const EVENTS = turnRows([
  attemptLog([
    call('Edit', { file_path: 'src/app.ts', old_string: 'a', new_string: 'a' }, null, answer),
    call('Bash', { command: 'npm run lint' }, 'Exit code 1', { state: 'failed' }),
  ]),
]);

function renderLog(presentation: TranscriptPresentation) {
  render(<EventList {...{ events: EVENTS, jobId, presentation }} />);
}

afterEach(cleanup);

describe('an edit that had nothing to change', () => {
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
    const [result] = turnRows([attemptLog([happened('tool_result', {}, answer)])]);
    render(<EventRow event={result} blockKey="result" />);
    const summary = screen.getByText(/Unmatched tool result/);

    expect(summary).toHaveTextContent('Unmatched tool result · Skipped');
    expect(summary.className).not.toMatch(/rose/);
  });
});
