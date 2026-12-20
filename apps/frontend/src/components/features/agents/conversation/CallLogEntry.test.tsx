// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import type { AgentEvent } from '../types';
import { RESULT_PREVIEW_LINES } from './CallLogEntry';
import { EventList, EventRow } from './ChatMessages';

// Detailed lists a run's calls as a log: a dot for how each ended, the tool and
// what it ran on, then its input and the first lines of its result.

type ToolUseEvent = Extract<AgentEvent, { kind: 'tool_use' }>;

const jobId = 'ajob_1';
const renderEvent = (event: AgentEvent, _index: number, blockKey: string) => (
  <EventRow event={event} blockKey={blockKey} />
);

function call(sourceEventId: number, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    detail: 'npm test',
    input: { command: 'npm test' },
    output: ['ok'],
    resultState: 'received',
    sourceEventId,
    ...change,
  };
}

function entries(events: AgentEvent[]): HTMLElement[] {
  render(<EventList {...{ events, jobId, renderEvent }} presentation="detailed" />);
  const hide = screen.getByRole('button', { name: /^Hide tool calls?$/ });
  const log = document.getElementById(hide.getAttribute('aria-controls')!)!;
  return Array.from(log.querySelectorAll('section'));
}

afterEach(cleanup);

describe('the call log of Detailed', () => {
  it('names each call with what it ran on, its input and its result', () => {
    const [entry] = entries([call(1)]);
    expect(entry).toHaveTextContent(/^Bash · Call 1\(npm test\)/);
    const [input, result] = entry.querySelectorAll('pre');
    expect(input).toHaveTextContent('"command": "npm test"');
    expect(result).toHaveTextContent('ok');
  });

  it('shows the first lines of a long result and opens to the rest', () => {
    const lines = Array.from({ length: RESULT_PREVIEW_LINES + 5 }, (_, n) => `line ${n + 1}`);
    const [entry] = entries([call(1, { output: lines })]);
    const result = entry.querySelectorAll('pre')[1];
    expect(result.textContent).toBe(lines.slice(0, RESULT_PREVIEW_LINES).join('\n'));

    const more = screen.getByRole('button', { name: '… +5 lines' });
    expect(more).toHaveAttribute('aria-expanded', 'false');
    expect(more).toHaveAttribute('aria-controls', result.id);
    fireEvent.click(more);
    expect(result.textContent).toBe(lines.join('\n'));
    fireEvent.click(screen.getByRole('button', { name: 'Show fewer lines' }));
    expect(result.textContent).toBe(lines.slice(0, RESULT_PREVIEW_LINES).join('\n'));
  });

  it('does not fold a result only one line past the preview', () => {
    const lines = Array.from({ length: RESULT_PREVIEW_LINES + 1 }, (_, n) => `line ${n + 1}`);
    const [entry] = entries([call(1, { output: lines })]);
    expect(entry.querySelectorAll('pre')[1].textContent).toBe(lines.join('\n'));
    expect(screen.queryByRole('button', { name: /lines$/ })).not.toBeInTheDocument();
  });

  it('marks a failed result in its text and says a waiting call is waiting', () => {
    const [failed, waiting] = entries([
      call(1, { output: ['boom'], outputIsError: true, resultState: 'failed' }),
      call(2, { output: undefined, resultState: 'waiting' }),
    ]);
    expect(failed.querySelectorAll('pre')[1]).toHaveClass('text-rose-700');
    expect(failed).toHaveTextContent('Call failed');
    expect(waiting).toHaveTextContent('Still running. The result appears here when the call ends.');
  });
});
