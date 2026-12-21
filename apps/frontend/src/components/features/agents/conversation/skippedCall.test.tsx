// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';
import { RUNNING_JOB } from '@/test/agentJobs';
import { displayEvents } from '../adapt/transcriptFold';
import type { AgentEvent } from '../types';
import { EventList, EventRow } from './ChatMessages';
import type { TranscriptPresentation } from './transcriptPresentation';

// Claude Code answers an edit that would change nothing with an error result,
// though the file is already as the agent wanted it. The host records that
// result as skipped (`native_tool_status: skipped`), and every view reads it
// as Skipped in grey. A call that failed stays red.

const jobId = 'ajob_1';
const DONE_JOB: AgentJobApi = { ...RUNNING_JOB, state: 'succeeded' };
/** What Claude Code tells the model about an edit whose two strings are the same. */
const NO_CHANGE =
  '<tool_use_error>No changes to make: old_string and new_string are exactly the same.' +
  '</tool_use_error>';

const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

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
  render(<EventList {...{ events, jobId, renderEvent, presentation }} />);
}

function chips(): HTMLElement[] {
  return within(screen.getByRole('list', { name: 'Tool calls' })).getAllByRole('listitem');
}

function mark(item: HTMLElement) {
  return item.querySelector<HTMLElement>('[data-outcome]')!;
}

afterEach(cleanup);

describe('an edit that had nothing to change', () => {
  it('folds into a skipped call that is no error', () => {
    const [edit] = displayEvents(LOG, DONE_JOB).filter((event) => event.kind === 'tool_use');
    expect(edit).toMatchObject({ resultState: 'skipped', outputIsError: false });
  });

  it.each(['standard', 'compact', 'detailed'] as const)(
    'reads Skipped on a plain chip in the %s view, beside a failed call in red',
    (presentation) => {
      renderLog(presentation);
      const [skipped, failed] = chips();

      expect(skipped).toHaveTextContent('Skipped');
      expect(skipped).not.toHaveTextContent('Call failed');
      expect(skipped.className).not.toMatch(/rose|amber/);
      expect(mark(skipped)).toHaveAttribute('data-outcome', 'skipped');
      expect(mark(skipped).className).toContain('text-muted');

      expect(failed).toHaveTextContent('Call failed');
      expect(mark(failed)).toHaveAttribute('data-outcome', 'failed');
    },
  );

  it('shows the runtime’s answer in grey in the call’s details', () => {
    renderLog('standard');
    fireEvent.click(screen.getByRole('button', { name: /^Show tool calls?$/ }));
    const hide = screen.getByRole('button', { name: /^Hide tool calls?$/ });
    const details = document.getElementById(hide.getAttribute('aria-controls')!)!;
    const section = within(details).getByText('Edit · Call 1').closest('section')!;

    expect(within(section).getByText('Skipped')).toBeVisible();
    expect(within(section).getByText(/No changes to make/)).not.toHaveClass('text-rose-700');
    // Its dot is grey; only the edit's own line counts keep their colours.
    expect(section.querySelector('.bg-rose-600')).toBeNull();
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
