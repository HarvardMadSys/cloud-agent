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

// A call the owner's Stop ended reads "Stopped by you" in grey, in every view.
// Claude Code answers it with a message to the model, which only the Detailed
// view shows, as the message sent to the agent. A call that failed stays red.
// Logs are shaped as the host records them, folded as the page folds them.
// The run's details draw each call as a log entry (CallLogEntry), where red is
// a rose dot or rose result text.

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

const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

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
  render(<EventList {...{ events, jobId, renderEvent, presentation }} />);
}

/** The run's chips, in the order of its calls. */
function chips(): HTMLElement[] {
  return within(screen.getByRole('list', { name: 'Tool calls' })).getAllByRole('listitem');
}

function mark(item: HTMLElement) {
  return item.querySelector<HTMLElement>('[data-outcome]')!;
}

/** Each call's details, opened where the view folds them. */
function openDetails() {
  const show = screen.queryByRole('button', { name: /^Show tool calls?$/ });
  if (show) fireEvent.click(show);
  const hide = screen.getByRole('button', { name: /^Hide tool calls?$/ });
  return document.getElementById(hide.getAttribute('aria-controls')!)!;
}

/** One call's section of the details, by its number in the run. */
function callSection(details: HTMLElement, number: number): HTMLElement {
  return within(details).getByText(`Bash · Call ${number}`).closest('section')!;
}

afterEach(cleanup);

describe('a call the owner stopped', () => {
  it.each(['standard', 'compact', 'detailed'] as const)(
    'reads Stopped by you on a plain chip in the %s view',
    (presentation) => {
      renderLog(presentation);

      const item = chips()[1];
      expect(item).toHaveTextContent('Stopped by you');
      expect(item).not.toHaveTextContent('Call failed');
      expect(item.className).not.toMatch(/rose|amber/);
      expect(mark(item)).toHaveAttribute('data-outcome', 'stopped');
      expect(mark(item).className).toContain('text-muted');
    },
  );

  it.each(['standard', 'compact'] as const)(
    'keeps the message to the agent out of its details in the %s view',
    (presentation) => {
      renderLog(presentation);
      const details = openDetails();
      const section = callSection(details, 2);

      expect(within(section).getByText('Stopped by you')).toBeVisible();
      expect(
        within(section).getByText('No output was recorded before the call stopped.'),
      ).toBeVisible();
      expect(screen.queryByText(/doesn't want to proceed/)).not.toBeInTheDocument();
      expect(screen.queryByText('Message sent to agent')).not.toBeInTheDocument();
      // Neither its dot, its mark nor its result is red.
      expect(section.querySelector('[class*="rose"]')).toBeNull();
    },
  );

  it('shows the message to the agent in the Detailed view, under its own heading', () => {
    renderLog('detailed');
    const section = callSection(openDetails(), 2);

    expect(within(section).getByText('Message sent to agent')).toBeVisible();
    const notice = within(section).getByText(/doesn't want to proceed/);
    expect(notice).toHaveTextContent(NOTICE);
    expect(notice.className).not.toMatch(/red|rose/);
    expect(section.querySelector('[class*="rose"]')).toBeNull();
  });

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
    const section = callSection(openDetails(), 1);

    expect(chips()[0]).toHaveTextContent('Stopped by you');
    expect(within(section).getByText(/line 1/)).toHaveClass('text-gray-800');
    expect(section.querySelector('[class*="rose"]')).toBeNull();
    expect(screen.queryByText('Message sent to agent')).not.toBeInTheDocument();
  });

  it('says Cancelled, not Stopped by you, when the owner did not stop the run', () => {
    renderLog('standard', LOG, { ...STOPPED_JOB, state: 'failed', cancel_requested: false });

    expect(chips()[1]).toHaveTextContent('Cancelled');
    expect(chips()[1]).not.toHaveTextContent('Stopped by you');
    // Whoever stopped it, the message is the model's, and grey.
    const section = callSection(openDetails(), 2);
    expect(
      within(section).getByText('No output was recorded before the call stopped.'),
    ).toBeVisible();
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
    'stays red with its output in the %s view',
    (presentation) => {
      renderLog(presentation);
      const failed = chips()[0];

      expect(failed).toHaveTextContent('Call failed');
      expect(failed.className).toMatch(/rose/);
      expect(mark(failed)).toHaveAttribute('data-outcome', 'failed');
      const section = callSection(openDetails(), 1);
      expect(within(section).getByText(/2 errors/)).toHaveClass('text-rose-700');
      expect(section.querySelector('.bg-rose-600')).not.toBeNull();
    },
  );
});
